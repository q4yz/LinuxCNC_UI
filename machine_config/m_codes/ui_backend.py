"""The machine backend, for programs LinuxCNC runs: user M-codes
(``[RS274NGC] USER_M_PATH``, ``M100``-``M199``) and anything else beside
them. Standard library only (LinuxCNC starts these with its own Python).

LinuxCNC 2.9 cannot REMAP M100-M199: each such code is an executable named
like the code, started with P and Q as ``argv[1..2]``. Every one of them is
a stub that hands its invocation to :func:`forward_user_mcode`::

    #!/usr/bin/env python3
    import os, sys
    sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
    import ui_backend
    sys.exit(ui_backend.forward_user_mcode(sys.argv))

A program that needs another endpoint uses :class:`Backend`::

    api = ui_backend.Backend()
    api.post("/api/v1/ace/change", {"slot": 2}, timeout=900)
    state = api.get("/api/v1/ace")

Calls carry LinuxCNC's machine token (``LINUXCNC_UI_MACHINE_TOKEN``, set
by the backend when it starts LinuxCNC, else ``backend/data/machine.token``);
a refused call raises :class:`BackendError` with the backend's reason.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any

BACKEND = "http://127.0.0.1:8000"
TOKEN_ENV = "LINUXCNC_UI_MACHINE_TOKEN"
#: ``machine_config/m_codes`` -> ``backend/data/machine.token``
TOKEN_FILE = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "backend", "data", "machine.token")
DEFAULT_TIMEOUT_S = 10.0
#: user M-codes that wait (heat up, ...): up to the backend's 30 min + margin
WAIT_CODES = frozenset({"M109", "M181", "M190"})
WAIT_TIMEOUT_S = 1860.0


class BackendError(RuntimeError):
    """The backend refused the call or could not be reached; the text says why."""


# @intent:INT-0108 Programs LinuxCNC starts reach the machine backend through one client module
def machine_token() -> str:
    value = os.environ.get(TOKEN_ENV, "").strip()
    if value:
        return value
    try:
        with open(TOKEN_FILE, encoding="utf-8") as fp:
            return fp.read().strip()
    except OSError:
        return ""


class Backend:
    """JSON calls to the machine backend with LinuxCNC's credential."""

    def __init__(self, url: str = BACKEND, token: str | None = None) -> None:
        self.url = url.rstrip("/")
        self.token = machine_token() if token is None else token

    # @intent:INT-0108 Programs LinuxCNC starts reach the machine backend through one client module
    def request(self, method: str, path: str, body: Any = None, timeout: float = DEFAULT_TIMEOUT_S) -> Any:
        """One call; the decoded JSON answer (None when empty)."""
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        req = urllib.request.Request(self.url + path, data=data, method=method.upper(), headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            raise BackendError(_detail(exc) or str(exc)) from None
        except OSError as exc:
            raise BackendError(f"the machine backend did not take it ({exc})") from None
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError:
            return raw.decode("utf-8", "replace")

    # @intent:INT-0108 Programs LinuxCNC starts reach the machine backend through one client module
    def get(self, path: str, timeout: float = DEFAULT_TIMEOUT_S) -> Any:
        return self.request("GET", path, timeout=timeout)

    # @intent:INT-0108 Programs LinuxCNC starts reach the machine backend through one client module
    def post(self, path: str, body: Any = None, timeout: float = DEFAULT_TIMEOUT_S) -> Any:
        return self.request("POST", path, {} if body is None else body, timeout=timeout)

    # @intent:INT-0108 Programs LinuxCNC starts reach the machine backend through one client module
    def mcode(self, code: str, p: float | None = None, q: float | None = None,
              timeout: float | None = None) -> Any:
        """``POST /api/v1/mcode``: a user M-code done by the backend
        (``p`` None: P was not given)."""
        code = code.upper()
        if timeout is None:
            timeout = WAIT_TIMEOUT_S if code in WAIT_CODES else DEFAULT_TIMEOUT_S
        body = {"code": code, "p": 0.0 if p is None else float(p), "q": 0.0 if q is None else float(q),
                "p_given": p is not None}
        return self.post("/api/v1/mcode", body, timeout=timeout)


# @intent:INT-0108 Programs LinuxCNC starts reach the machine backend through one client module
def _detail(exc: urllib.error.HTTPError) -> str:
    try:
        detail = json.loads(exc.read().decode("utf-8", "replace")).get("detail", "")
    except Exception:  # noqa: BLE001 - no JSON body: the status line says it
        return ""
    return detail if isinstance(detail, str) else json.dumps(detail)


# @intent:INT-0108 Programs LinuxCNC starts reach the machine backend through one client module
def forward_user_mcode(argv: list[str], backend: Backend | None = None) -> int:
    """A user M-code's whole program: the code is the file's name, P and Q
    are ``argv[1..2]``. The exit code LinuxCNC sees: 0 done, 1 refused (the
    reason on stderr, which LinuxCNC shows as the error)."""
    code = os.path.basename(argv[0]).upper()
    p = float(argv[1]) if len(argv) > 1 else None
    q = float(argv[2]) if len(argv) > 2 else None
    try:
        (backend or Backend()).mcode(code, p, q)
    except BackendError as exc:
        print(f"{code}: {exc}", file=sys.stderr)
        return 1
    return 0


__all__ = ["BACKEND", "Backend", "BackendError", "forward_user_mcode", "machine_token"]
