"""The MCP server for the assistant (``/mcp`` on the system backend).

Its tools are the backends' OpenAPI operations
(:mod:`core.openapi_tools`), read from each backend's live
``/openapi.json`` — no tool is defined here. A backend that is down
(the machine backend while LinuxCNC is stopped) simply contributes no
tools until it is back.

Every call goes to the REST API with the agent token
(:mod:`core.agent_token`), so the backend treats it as the ``agent``
role and its permission check decides — whoever connects to ``/mcp``
gets the agent's rights, never more.

Operations the agent may only use after the operator confirms
(``x-agent: confirm``) wait in :mod:`services.AgentConfirmationService`
until the operator approves or denies them in the assistant panel; an
approved one is sent with a signed approval of exactly that request
(:mod:`core.agent_approval`), which the backend checks.

Transport: MCP Streamable HTTP, stateless, JSON responses.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time
from typing import TYPE_CHECKING, Any, AsyncIterator, Mapping

import httpx
from starlette.types import Receive, Scope, Send

if TYPE_CHECKING:
    from mcp import types
    from mcp.server.lowlevel import Server
    from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

from core.agent_approval import HEADER as APPROVAL_HEADER, sign
from core.agent_token import agent_token
from core.openapi_tools import AgentTool, build_request, tools_from_openapi
from services.AgentConfirmationService import AgentConfirmationService, Decision, get_agent_confirmation_service

logger = logging.getLogger("backend.system.mcp")

#: UI setting: offer the ``confirm`` operations (each waits for the
#: operator). Unset: on. Off: the assistant only reads and may E-stop.
ALLOW_ACTIONS_KEY = "assistant.allow_actions"


# @intent:INT-0082 The assistant reaches the machine only through the MCP server's agent-role tools
def actions_allowed() -> bool:
    """The operator lets the assistant ask to run actions (``assistant.allow_actions``)."""
    from exceptions import NotFoundError
    from services.UiSettingsService import get_ui_settings_service

    try:
        return get_ui_settings_service().read(ALLOW_ACTIONS_KEY) is not False
    except (NotFoundError, LookupError):
        return True
    except Exception as exc:  # noqa: BLE001 - fail closed on unexpected settings error
        logger.warning(
            "MCP: failed to read %s (%s); defaulting to actions disallowed",
            ALLOW_ACTIONS_KEY, exc,
        )
        return False
#: How long a backend's tool list is reused before re-reading its schema (s).
CATALOG_TTL = 5.0
#: Longest tool result handed to the agent (characters).
MAX_RESULT = 60_000

DEFAULT_BACKENDS = {
    "machine": os.environ.get("LINUXCNC_UI_MACHINE_URL", "http://127.0.0.1:8000"),
    "system": os.environ.get("LINUXCNC_UI_SYSTEM_URL", "http://127.0.0.1:8001"),
}

INSTRUCTIONS = (
    "Tools for a LinuxCNC machine (a CNC mill or a 3D printer) run through LinuxCNC UI. "
    "machine_* tools talk to the running machine (state, positions, temperatures, I/O, "
    "calibrations); system_* tools to the always-on system service (programs, profiles, "
    "macros, settings, versions). You act with the 'agent' role: you may read everything and "
    "engage the E-stop; actions that move, heat or change the machine are shown to the operator "
    "and only run once they approve (the call waits up to two minutes; a denial comes back as an "
    "error with their reason). Say what you are about to do and why before calling such a tool. "
    "Machine tools are missing while LinuxCNC is stopped."
)


class ToolCatalog:
    """The agent's tools, read from the backends' OpenAPI documents."""

    def __init__(
        self,
        clients: Mapping[str, httpx.AsyncClient],
        *,
        ttl: float = CATALOG_TTL,
        offer_confirm: bool | None = None,
        confirmations: AgentConfirmationService | None = None,
    ) -> None:
        self._clients = dict(clients)
        self._confirmations = confirmations or get_agent_confirmation_service()
        self._ttl = ttl
        self._offer_confirm = offer_confirm
        self._cache: dict[tuple[str, bool], tuple[float, list[AgentTool]]] = {}

    # @intent:INT-0082 The assistant reaches the machine only through the MCP server's agent-role tools
    def offer_confirm(self) -> bool:
        return self._offer_confirm if self._offer_confirm is not None else actions_allowed()

    # @intent:INT-0082 The assistant reaches the machine only through the MCP server's agent-role tools
    async def _backend_tools(self, backend: str) -> list[AgentTool]:
        offer = self.offer_confirm()
        cached = self._cache.get((backend, offer))
        if cached and time.monotonic() - cached[0] < self._ttl:
            return cached[1]
        try:
            response = await self._clients[backend].get("/openapi.json", timeout=5.0)
            response.raise_for_status()
            tools = tools_from_openapi(backend, response.json(), offer_confirm=offer)
        except (httpx.HTTPError, ValueError) as exc:
            logger.info("MCP: %s backend unavailable (%s); its tools are left out", backend, exc)
            tools = []
        self._cache[(backend, offer)] = (time.monotonic(), tools)
        return tools

    # @intent:INT-0082 The assistant reaches the machine only through the MCP server's agent-role tools
    async def tools(self) -> dict[str, AgentTool]:
        out: dict[str, AgentTool] = {}
        for backend in self._clients:
            for tool in await self._backend_tools(backend):
                out[tool.name] = tool
        return out

    # @intent:INT-0082 The assistant reaches the machine only through the MCP server's agent-role tools
    async def call(self, name: str, arguments: Mapping[str, Any] | None) -> types.CallToolResult:
        tool = (await self.tools()).get(name)
        if tool is None:
            return _error(f"Unknown tool '{name}' (or its backend is not running).")
        try:
            request = build_request(tool, arguments)
        except ValueError as exc:
            return _error(str(exc))
        headers = {"Authorization": f"Bearer {agent_token()}"}
        body = b""
        if request.text is not None:
            headers["Content-Type"] = "text/plain"
            body = request.text.encode()
        elif request.json is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(request.json).encode()
        client = self._clients[tool.backend]
        outgoing = client.build_request(request.method, request.path, params=request.params, content=body, headers=headers, timeout=60.0)
        if tool.level == "confirm":
            item = await self._confirmations.request(
                tool=tool.name,
                summary=tool.summary,
                method=request.method,
                path=outgoing.url.path,
                arguments=dict(arguments or {}),
                permission=tool.permission,
            )
            if item.decision is not Decision.APPROVED:
                why = f": {item.reason}" if item.reason else ""
                verb = "declined" if item.decision is Decision.DENIED else "did not answer"
                return _error(f"The operator {verb}{why}. Nothing was done.")
            outgoing.headers[APPROVAL_HEADER] = sign(
                request.method, outgoing.url.raw_path.split(b"?", 1)[0], outgoing.url.query, body
            )
        try:
            response = await client.send(outgoing)
        except httpx.HTTPError as exc:
            return _error(f"The {tool.backend} backend did not answer: {exc}")
        logger.info("MCP agent call: %s %s -> %s", request.method, request.path, response.status_code)
        return _result(response)


# @intent:INT-0082 The assistant reaches the machine only through the MCP server's agent-role tools
def _error(text: str) -> types.CallToolResult:
    from mcp import types

    return types.CallToolResult(content=[types.TextContent(type="text", text=text)], is_error=True)


# @intent:INT-0082 The assistant reaches the machine only through the MCP server's agent-role tools
def _result(response: httpx.Response) -> types.CallToolResult:
    from mcp import types

    text = response.text
    structured: dict[str, Any] | None = None
    try:
        parsed = response.json()
        if isinstance(parsed, dict):
            structured = parsed
        text = json.dumps(parsed, ensure_ascii=False)
    except ValueError:
        pass
    if len(text) > MAX_RESULT:
        text, structured = text[:MAX_RESULT] + "\n[truncated]", None
    if response.status_code >= 400:
        text = f"HTTP {response.status_code}: {text}"
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=text or f"HTTP {response.status_code}")],
        structured_content=structured,
        is_error=response.status_code >= 400,
    )


# @intent:INT-0082 The assistant reaches the machine only through the MCP server's agent-role tools
def _mcp_tool(tool: AgentTool) -> types.Tool:
    from mcp import types

    return types.Tool(
        name=tool.name,
        description=tool.description,
        input_schema=tool.input_schema,
        annotations=types.ToolAnnotations(
            read_only_hint=tool.read_only,
            destructive_hint=tool.method == "DELETE",
            idempotent_hint=tool.method in ("GET", "PUT", "DELETE"),
            open_world_hint=False,
        ),
    )


# @intent:INT-0082 The assistant reaches the machine only through the MCP server's agent-role tools
def build_server(catalog: ToolCatalog) -> Server[Any]:
    from mcp import types
    from mcp.server.lowlevel import Server

    # @intent:INT-0082 The assistant reaches the machine only through the MCP server's agent-role tools
    async def list_tools(ctx: Any, params: Any) -> types.ListToolsResult:
        return types.ListToolsResult(tools=[_mcp_tool(t) for t in (await catalog.tools()).values()])

    # @intent:INT-0082 The assistant reaches the machine only through the MCP server's agent-role tools
    async def call_tool(ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        return await catalog.call(params.name, params.arguments)

    return Server(
        "linuxcnc-ui",
        version="1.0.0",
        title="LinuxCNC UI",
        instructions=INSTRUCTIONS,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


class McpEndpoint:
    """The ASGI app behind ``/mcp``; :meth:`run` (in the app's lifespan)
    starts the tool catalog and tears down the session manager on exit.
    The ``mcp`` SDK and session manager are initialized lazily on the first
    ``/mcp`` request so a 1 GB board that never uses MCP never imports it."""

    def __init__(self, backends: Mapping[str, str] | None = None, clients: Mapping[str, httpx.AsyncClient] | None = None):
        self._backends = dict(backends or DEFAULT_BACKENDS)
        self._clients = clients
        self._manager: StreamableHTTPSessionManager | None = None
        self._stack: contextlib.AsyncExitStack | None = None
        self._manager_lock: asyncio.Lock | None = None
        #: The running server's catalog (for ``/api/v1/agent/status``).
        self.catalog: ToolCatalog | None = None

    # @intent:INT-0082 The assistant reaches the machine only through the MCP server's agent-role tools
    @contextlib.asynccontextmanager
    async def run(self) -> AsyncIterator[None]:
        async with contextlib.AsyncExitStack() as stack:
            clients = self._clients or {
                name: await stack.enter_async_context(httpx.AsyncClient(base_url=url)) for name, url in self._backends.items()
            }
            self._stack = stack
            self._manager_lock = asyncio.Lock()
            self.catalog = ToolCatalog(clients)
            try:
                yield
            finally:
                self._manager, self.catalog, self._stack, self._manager_lock = None, None, None, None

    # @intent:INT-0082 The assistant reaches the machine only through the MCP server's agent-role tools
    async def _ensure_manager(self) -> StreamableHTTPSessionManager | None:
        if self._manager is not None:
            return self._manager
        if self.catalog is None or self._stack is None or self._manager_lock is None:
            return None
        async with self._manager_lock:
            if self._manager is None and self.catalog is not None and self._stack is not None:
                from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

                manager = StreamableHTTPSessionManager(app=build_server(self.catalog), stateless=True, json_response=True)
                await self._stack.enter_async_context(manager.run())
                self._manager = manager
        return self._manager

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        manager = await self._ensure_manager()
        if manager is None:
            body = b'{"detail":"MCP server not running"}'
            await send({"type": "http.response.start", "status": 503, "headers": [(b"content-type", b"application/json")]})
            await send({"type": "http.response.body", "body": body})
            return
        await manager.handle_request(scope, receive, send)


mcp_endpoint = McpEndpoint()

__all__ = ["ALLOW_ACTIONS_KEY", "DEFAULT_BACKENDS", "McpEndpoint", "ToolCatalog", "actions_allowed", "build_server", "mcp_endpoint"]
