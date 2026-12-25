"""LinuxCNC Web API — system service (FastAPI application).

The always-running half of the two-service backend split. It owns
every domain that must stay reachable while the machine (or the
machine backend) is down:

* machineconfig — profile CRUD, compile, deploy, machine templates
* programs — NGC file uploads for ``nc_files/``
* macros — macro/m-code file CRUD (the ``/start`` execution endpoint
  lives in the machine backend)
* system — version / update
* machine lifecycle — start/stop the ``linuxcnc`` process and switch
  the active machine (compile → deploy → restart)

The machine-coupled domains (telemetry WebSocket, NML state/MDI
commands, jogging, program execution, tools, temperature, cameras)
live in the machine backend (``backend/machine/main.py``) on port
8000; nginx routes this service's path prefixes to port 8001.
"""
import logging
import sys
from contextlib import asynccontextmanager
from pathlib import Path

# Make the shared library (backend/common/) importable regardless of
# the working directory uvicorn was launched from.
_COMMON_DIR = Path(__file__).resolve().parents[1] / "common"
if str(_COMMON_DIR) not in sys.path:
    sys.path.insert(0, str(_COMMON_DIR))

from fastapi import Depends, FastAPI

from core.auth import annotate_openapi, make_authorize
from core.permissions import SYSTEM_ROUTES
from services.AgentMcpService import mcp_endpoint
from fastapi.middleware.cors import CORSMiddleware

from core.ui_log import setup_ui_logging, tag_std_streams
from domain_file_services.paths import UI_SYSTEM_LOG_FILE

from routers import (
    FilesRouter,
    bed_mesh as bed_mesh_router,
    SystemRouter,
    machine_lifecycle as machine_lifecycle_router,
    machine_models as machine_models_router,
    machineconfig as machineconfig_router,
    macros as macros_router,
    moonraker as moonraker_router,
    octoprint as octoprint_router,
    ui_settings as ui_settings_router,
    agent_confirmations as agent_confirmations_router,
    agent_chat as agent_chat_router,
    auth as auth_router,
)


# Configure global logging: stderr plus this service's own UI log file
# (not under pytest — a test run must not fill the real log). Every
# stdout/stderr line starts with "UI: " — the machine backend's land in
# LinuxCNC's log (core.ui_log).
if "pytest" not in sys.modules:
    tag_std_streams()
setup_ui_logging(None if "pytest" in sys.modules else UI_SYSTEM_LOG_FILE)
logger = logging.getLogger("backend.system.main")


# System-owned per-domain routers (``/api/v1/modules/<id>``).
_MODULE_ROUTERS = [
    bed_mesh_router.router,
    machineconfig_router.router,
    macros_router.router,
]


# @intent:INT-0073 The system backend stays up while the machine is down and owns config, files and the lifecycle
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Probe OpenAPI generation at startup.

    Note: exception handlers must NOT be registered here. The
    middleware stack is built from a snapshot of
    ``app.exception_handlers`` before the lifespan body runs
    (verified on FastAPI 0.136 / Starlette 1.0), so a handler added
    at this point never intercepts anything — every parser error
    then crashes the request as a raw 500. Registration happens at
    app construction below instead.
    """
    try:
        schema = app.openapi()
        logger.info(
            "OpenAPI schema ready: %d paths, %d components",
            len(schema.get("paths", {})),
            len(schema.get("components", {}).get("schemas", {})),
        )
        # Drop the cached dict so idle RAM stays small; FastAPI regenerates
        # it on demand if /openapi.json or MCP is actually requested.
        app.openapi_schema = None
    except Exception:  # noqa: BLE001 - we WANT every error here
        logger.exception("OpenAPI schema generation failed at startup")

    # The device booted: LinuxCNC comes up too, in E-stop (Settings ->
    # Machine -> "Start LinuxCNC with the device").
    if "pytest" not in sys.modules:
        from core.machine_token import machine_token
        from services.MachineAutostart import start_in_background
        from services.linuxcnc_process import deprioritise_ui_for_oom

        # Under memory pressure the kernel kills the UI, not LinuxCNC.
        deprioritise_ui_for_oom()
        machine_token()  # the file the M-code programs fall back to exists

        start_in_background()

    # The assistant's MCP server (/mcp): tools from the OpenAPI schemas.
    async with mcp_endpoint.run():
        yield

    logger.info("Shutting down system service...")


# @intent:INT-0073 The system backend stays up while the machine is down and owns config, files and the lifecycle
def register_machineconfig_exception_handlers(app: FastAPI) -> None:
    """Attach the structured ``ConfigValidationError`` handler.

    Covers both the machineconfig router's generate endpoint and the
    lifecycle router's switch endpoint (which compiles too). Must be
    called BEFORE the first request — see the lifespan note above.
    """
    machineconfig_router.register_exception_handlers(app)


# Initialise FastAPI app
app = FastAPI(
    title="LinuxCNC System Service",
    description=(
        "Always-running system REST API: machine configuration "
        "(profiles, compile, deploy), program uploads, macro CRUD, "
        "version/update and the LinuxCNC machine lifecycle."
    ),
    version="1.0.0",
    lifespan=lifespan,
    # Every route checks the caller's permission (core/permissions.py).
    dependencies=[Depends(make_authorize(SYSTEM_ROUTES))],
)

# Allow CORS for local frontend development (e.g., Vite dev server on
# port 5173).
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Structured 400 envelope for every ConfigValidationError the parser
# raises (issue #99) — registered at construction so the middleware
# stack's snapshot of exception handlers includes it. Registering in
# lifespan is too late: the stack is built before the lifespan body
# runs, and a late registration silently degrades every parser error
# to a raw 500 crash (the exact bug seen on POST /machines/generate).
register_machineconfig_exception_handlers(app)


# System surface: version / update / machine lifecycle.
app.include_router(SystemRouter.router)
# Accounts and logins (#131).
app.include_router(auth_router.router)

# Central UI settings (single settings.json) — lives here so it stays
# available while the machine backend is offline.
app.include_router(ui_settings_router.router)
# The assistant's actions waiting for the operator (approve / deny).
app.include_router(agent_confirmations_router.router)
# The in-app assistant (chat + its API key / model).
app.include_router(agent_chat_router.router)
app.include_router(machine_lifecycle_router.router)
# The 3D models of the machine's parts (3D viewer).
app.include_router(machine_models_router.router)

# Program file uploads (nc_files/), and the OctoPrint-compatible API
# slicers (Orca, PrusaSlicer, Cura) send G-code through.
app.include_router(FilesRouter.router)
app.include_router(octoprint_router.router)
# OrcaSlicer reads the AMS filament (Moonraker subset).
app.include_router(moonraker_router.router)

# Per-domain routers.
for _router in _MODULE_ROUTERS:
    app.include_router(_router)


# @intent:INT-0073 The system backend stays up while the machine is down and owns config, files and the lifecycle
@app.get("/", openapi_extra={"x-mcp": False})  # duplicate of the health check
def read_root():
    """Root health check endpoint."""
    return {"status": "ok", "service": "LinuxCNC UI System Service"}


# MCP for the assistant (not an API route: no permission of its own —
# its calls go back through the API as the agent role).
app.add_route("/mcp", mcp_endpoint, methods=["GET", "POST", "DELETE"])

annotate_openapi(app, SYSTEM_ROUTES)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",  # import-string form is required when reload=True
        host="127.0.0.1",
        port=8001,
    )
