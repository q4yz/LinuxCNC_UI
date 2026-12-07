"""Read-only SIGILL diagnostic for the machineconfig boot path.

The Linux debian machine's lifespan crashes with SIGILL right after the
``INFO:backend.main:Starting LinuxCNC background tasks...`` log line
but before any subsequent module mount messages reach stdout. SIGILL
is a kernel-level signal that Python cannot catch via ``try/except``
(only ``Exception`` subclasses are caught; ``BaseException`` / signals
are not). The diagnostic therefore runs narrow probes one at a time
with line-buffered stdout and no broad except:

* If a probe raises a Python ``Exception``, the script logs
  ``FAILED: <name>: <exc>`` and moves to the next probe.
* If a probe triggers SIGILL, the Python process is killed by the
  kernel before any line can be printed for it. The **last line on
  stdout** identifies the probe that killed the process.

Output is deliberately redundant (``print`` writes the line and
``sys.stdout.flush()`` after every probe) so terminal buffering
cannot hide the result. The script exits 0 if every probe passes,
1 on the first Python-level failure, or is killed by SIGILL
(returncode reported as -4 / 132 by the shell).

Probes execute in the order they would be exercised at lifespan boot:

1. ``import pydantic_core`` — pydantic_core Rust .so loads at all.
2. ``HardwareJson.model_rebuild(force=True)`` — full schema recompile
   on the v2 model. **Prime suspect** for SIGILL via pydantic_core:
   forces a recompile of the forward-referenced ``mcus`` list,
   exercises pydantic_core's compile path differently than lazy
   first-use.
3. ``from routers.machineconfig import setup`` + ``setup()`` —
   machineconfig module on_load cycle without FastAPI boot.
4. ``from main import app; len(app.openapi())`` — full OpenAPI
   schema, the endpoint the codegen script fetches.

The camera module no longer requires its own probe. The previous
regression net (Probe 6) covered the OpenCV-era ``cv2`` SIGILL risk;
the camera module now delegates streaming to ``ustreamer``, an
external binary spawned by the supervisor rather than imported as a
Python wheel. The lifespan no longer touches a third-party native
library for camera streaming.

Run from the repo root via the companion ``scripts/run_diag_lifespan.sh``
wrapper which sets a 30-second timeout.
"""

from __future__ import annotations

import sys
import traceback
from pathlib import Path
from typing import Callable

# Make the backend/ root importable regardless of where the script
# is invoked from. The probes use absolute imports
# (``from modules.machineconfig..``) that resolve against this path.
_BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))


# @intent:INT-0073 The system backend stays up while the machine is down and owns config, files and the lifecycle
def _banner(label: str) -> None:
    print(f"\n========== {label} ==========", flush=True)


# @intent:INT-0073 The system backend stays up while the machine is down and owns config, files and the lifecycle
def _run(label: str, fn) -> bool:
    """Invoke ``fn`` and report its outcome.

    Returns ``True`` on success, ``False`` if a Python exception was
    raised. The function deliberately does NOT catch
    :class:`BaseException` — SIGILL/SIGSEGV propagate to the kernel
    so the caller can see ``last log line == killed probe``.
    """
    print(f"START: {label}", flush=True)
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 - intentional narrow catch
        print(f"FAILED: {label}: {type(exc).__name__}: {exc}", flush=True)
        traceback.print_exc()
        sys.stdout.flush()
        return False
    print(f"OK: {label}", flush=True)
    sys.stdout.flush()
    return True


# @intent:INT-0073 The system backend stays up while the machine is down and owns config, files and the lifecycle
def _probe_pydantic_core() -> None:
    import pydantic_core  # noqa: F401 - import-only probe


# @intent:INT-0073 The system backend stays up while the machine is down and owns config, files and the lifecycle
def _probe_model_rebuild() -> None:
    from models.machineconfig.HardwareJsonModels import (
        HardwareJson,
    )

    HardwareJson.model_rebuild(force=True)


# @intent:INT-0073 The system backend stays up while the machine is down and owns config, files and the lifecycle
def _probe_machineconfig_router() -> None:
    from routers.machineconfig import router as machineconfig_router

    # Touch the router to ensure its decorators executed cleanly.
    _ = len(machineconfig_router.routes)


# @intent:INT-0073 The system backend stays up while the machine is down and owns config, files and the lifecycle
def _probe_openapi_schema() -> None:
    from main import app

    schema = app.openapi()
    paths = len(schema.get("paths", {}))
    schemas = len(schema.get("components", {}).get("schemas", {}))
    if paths == 0:
        raise RuntimeError(
            "OpenAPI schema generated with 0 paths — partial generation"
        )
    print(f"  paths={paths} components={schemas}", flush=True)


PROBES: list[tuple[str, Callable[[], None]]] = [
    ("1_pydantic_core_import", _probe_pydantic_core),
    ("2_hardware_json_model_rebuild_force", _probe_model_rebuild),
    ("3_machineconfig_router_import", _probe_machineconfig_router),
    ("4_openapi_schema_generation", _probe_openapi_schema),
]


# @intent:INT-0073 The system backend stays up while the machine is down and owns config, files and the lifecycle
def main() -> int:
    print("LinuxCNC_UI lifespan SIGILL diagnostic", flush=True)
    print(f"Python: {sys.executable} ({sys.version.split()[0]})", flush=True)
    print(f"Platform: {sys.platform}", flush=True)

    failures = 0
    for label, probe in PROBES:
        _banner(label)
        if not _run(label, probe):
            failures += 1
            # Continue past Python-level failures so the operator
            # gets a complete failure list. SIGILL/SIGSEGV are not
            # caught (no BaseException) and abort the process
            # before this point — that's exactly the signal we want.
            continue

    _banner("summary")
    total = len(PROBES)
    if failures == 0:
        print(f"all {total} probes passed", flush=True)
        return 0
    print(f"{failures}/{total} probes failed", flush=True)
    return 1


if __name__ == "__main__":
    sys.exit(main())
