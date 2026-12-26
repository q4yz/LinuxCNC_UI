"""LinuxCNC Web API — machine backend (FastAPI application).

Owns everything that needs a live LinuxCNC session: the 10 Hz
WebSocket telemetry, NML state/mode/MDI commands, jogging, homing,
program execution, tools/temperature HAL interactions, the HAL layout
editor feed and the USB cameras. The config-file domains
(machineconfig profiles/compile/deploy, program uploads, macro CRUD,
system version/update and the machine lifecycle) live in the system
service (``backend/system/main.py``), which stays reachable even when
this backend or the machine itself is down.

Boot order
----------

1. ``backend/common`` is pushed onto ``sys.path`` so the shared
   library (domain file services, exceptions, …)
   resolves no matter which working directory uvicorn was started
   from.
2. ``FastAPI(...)`` is constructed.
3. CORS middleware is added.
4. The legacy flat routers (``BaseThreadRouter`` /
   ``ServoThreadRouter``) and the HAL layout router are mounted.
5. The machine-owned per-domain routers are mounted under
   ``/api/v1/modules/<id>``, plus the macros ``/start`` execution
   router. (UI settings live in the system service.)
6. The lifespan handler boots hardware preloads, starts the
   telemetry loop, and (when the ``jog_watchdog`` package was
   preserved) starts the watchdog.
"""
import asyncio
import logging
import os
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
from core.permissions import MACHINE_ROUTES
from fastapi.middleware.cors import CORSMiddleware

from core.ui_log import setup_ui_logging, tag_std_streams
from domain_file_services.paths import UI_MACHINE_LOG_FILE

from dtos.pins.HalPin import HalPin
from exceptions import register_command_error_handler
from hardware import HAS_HAL, get_stat_channel
from hardware.Connection import connect_command_channels
from hardware.mock.LinuxCNCMock import mock_system
from hardware.mock.seed import reseed_from_hardware_json
from routers import (
    BaseThreadRouter,
    ServoThreadRouter,
    axis as axis_router,
    camera as camera_router,
    hal as hal_router,
    hal_scope as hal_scope_router,
    macro_start as macro_start_router,
    bed_mesh as bed_mesh_router,
    io as io_router,
    z_tilt as z_tilt_router,
    leds as leds_router,
    print_tuning as print_tuning_router,
    ams as ams_router,
    calibration as calibration_router,
    jobs as jobs_router,
    bed_check as bed_check_router,
    spaghetti as spaghetti_router,
    timelapse as timelapse_router,
    mcode as mcode_router,
    mcu as mcu_router,
    program as program_router,
    state as state_router,
    temperature as temperature_router,
    tools as tools_router,
)
from services.HalPinServices import hal_pin_services
from services.hal.HalScopeService import get_hal_scope_service
from services.program.PrintTuningService import get_print_tuning_service
from services.calibration.ShaperService import get_shaper_service
from services.calibration.PidCalibrateService import get_pid_calibrate_service
from services.calibration.ResonanceService import get_resonance_service
from services.machine.ServoThreadService import (
    get_servo_thread_service,
)
from services.io.FansService import get_fans_service
from services.machine.McuService import get_mcu_service
from services.program.ProgramService import get_program_lifecycle_service
from services.machine.StateService import get_state_service
from services.temperature.TemperatureService import get_temperature_service
from services.tools.ToolsService import get_tools_service
from services.machine.ConsoleLogger import get_console_logger
from services.motion.BedMeshService import get_bed_mesh_service
from services.io.IoService import get_io_service
from services.motion.ZTiltService import get_z_tilt_service
from services.io.LedService import get_led_service



# Configure global logging: stderr plus this service's own UI log file
# (not under pytest — a test run must not fill the real log). Every
# stdout/stderr line starts with "UI: " — the machine backend's land in
# LinuxCNC's log (core.ui_log).
if "pytest" not in sys.modules:
    tag_std_streams()
setup_ui_logging(None if "pytest" in sys.modules else UI_MACHINE_LOG_FILE)
logger = logging.getLogger("backend.machine.main")


# Machine-owned per-domain routers (``/api/v1/modules/<id>``).
_MODULE_ROUTERS = [
    axis_router.router,
    state_router.router,
    program_router.router,
    temperature_router.router,
    tools_router.router,
    camera_router.router,
]


# Service singletons are pre-warmed by the legacy main; we keep
# the same import surface so the ``__main__`` block stays sane.
tool_service = get_tools_service()
sensor_service = get_temperature_service()
state_service = get_state_service()
fans_service = get_fans_service()
mcu_service = get_mcu_service()
program_service = get_program_lifecycle_service()


#: Set at the start of shutdown; reported by ``/api/v1/health``.
_shutting_down = False


# @intent:INT-0050 The machine backend creates every webgui HAL pin before ready(), then writes start values
def setup_hal_pins() -> None:
    """Every HAL-pin service queues its pins, the ``webgui`` component is
    locked, then each writes its start values (``services.HalPinService``)."""
    services = hal_pin_services()
    for service in services:
        service.preload_hal_pins()
    HalPin.initialize_component()
    for service in services:
        service.apply_initial()


# @intent:INT-0050 The machine backend creates every webgui HAL pin before ready(), then writes start values
@asynccontextmanager
async def lifespan(app: FastAPI):
    """FastAPI Lifespan Context Manager.

    Handles startup and shutdown events cleanly: fires up the
    background telemetry task, the optional jog safety watchdog,
    and tears every domain down on shutdown.
    """
    # Seed the mock hardware layer's sensor + spindle dicts from the
    # active ``hardware.json`` so the base-thread snapshot's
    # ``sensors`` and ``tools`` blocks are populated on the very
    # first request. The seed used to run eagerly in
    # ``hardware.linuxcnc_mock`` at import time, but it was
    # deferred to :func:`reseed_from_hardware_json` to break the
    # hardware -> temperature -> hardware circular import.
    if not HAS_HAL:
        setup_hal_pins()

        reseed_from_hardware_json()
        mock_system.start_simulation()

    # Start the continuous WebSocket publisher.
    task_telemetry = asyncio.create_task(
        get_servo_thread_service().telemetry_loop()
    )

    # The processes that send to LinuxCNC (one only for stops).
    connect_command_channels()

    # Per-domain lifecycle hooks.
    start_watchdog_if_available()
    # The active bed mesh into the realtime bedmesh component (only with [bed_mesh]).
    from services.motion.BedMeshLoader import get_bed_mesh_loader

    get_bed_mesh_loader().start()

    # Input shaper time alignment: Z / the extruder delayed like X / Y.
    from services.calibration.ShaperService import get_shaper_service

    get_shaper_service().start_alignment()

    # The AMS link and its tool change hand-over (only with an [ams]).
    from services.filament.AmsService import get_ams_service

    try:
        await get_ams_service().start()
    except Exception as exc:  # noqa: BLE001 - the machine must come up without its filament unit
        logger.error("AMS start failed: %s", exc)

    # The print statistics (a row per job) and the timelapse recorder.
    from services.camera.TimelapseService import get_timelapse_service
    from services.program.JobHistory import get_job_history

    get_job_history()
    get_timelapse_service().start()

    # The empty-bed check before Z homes (off unless switched on).
    from services.vision.BedCheckService import get_bed_check_service

    get_bed_check_service().start()

    # Spaghetti detection while printing (off unless switched on).
    from services.vision.SpaghettiService import get_spaghetti_service

    get_spaghetti_service().start()

    # Probe OpenAPI schema generation now that every router is
    # mounted. A regression that triggers a silent partial
    # generation should surface a loud traceback here rather than
    # an empty /openapi.json at runtime.
    try:
        schema = app.openapi()
        logger.info(
            "OpenAPI schema ready: %d paths, %d components",
            len(schema.get("paths", {})),
            len(schema.get("components", {}).get("schemas", {})),
        )
        app.openapi_schema = None
    except Exception:  # noqa: BLE001 - we WANT every error here
        logger.exception("OpenAPI schema generation failed at startup")

    yield

    # Shutdown — LinuxCNC's ``halcmd unloadusr`` waits for this process,
    # so every step is bounded and none may abort the others.
    global _shutting_down
    _shutting_down = True
    logger.info("Shutting down LinuxCNC background tasks...")
    stop_watchdog_if_running()
    try:
        from services.motion.BedMeshLoader import get_bed_mesh_loader

        get_bed_mesh_loader().stop()
        from services.calibration.ShaperService import get_shaper_service

        get_shaper_service().stop_alignment()
    except Exception as exc:  # noqa: BLE001 - defensive
        logger.warning("bed mesh loader stop failed: %s", exc)
    try:
        from services.camera.TimelapseService import get_timelapse_service

        await asyncio.wait_for(get_timelapse_service().stop(), timeout=2.0)
    except Exception as exc:  # noqa: BLE001 - defensive
        logger.warning("timelapse stop failed: %s", exc)
    try:
        await asyncio.wait_for(get_spaghetti_service().stop(), timeout=2.0)
    except Exception as exc:  # noqa: BLE001 - defensive
        logger.warning("spaghetti detection stop failed: %s", exc)
    try:
        await asyncio.wait_for(get_ams_service().stop(), timeout=3.0)
    except Exception as exc:  # noqa: BLE001 - defensive
        logger.warning("AMS shutdown failed: %s", exc)
    task_telemetry.cancel()
    try:
        await asyncio.wait_for(task_telemetry, timeout=2.0)
    except (asyncio.CancelledError, asyncio.TimeoutError):
        pass
    except Exception as exc:  # noqa: BLE001 - defensive
        logger.warning("Telemetry loop ended with %s during shutdown", exc)
    try:
        await asyncio.wait_for(get_servo_thread_service().close_all(), timeout=3.0)
    except Exception as exc:  # noqa: BLE001 - defensive
        logger.warning("Closing WebSocket clients failed during shutdown: %s", exc)
    try:
        await asyncio.wait_for(camera_router.stop_manager_async(), timeout=5.0)
    except Exception as exc:  # noqa: BLE001 - defensive
        logger.warning("Camera shutdown failed: %s", exc)
    # Flush the persistent console history so any in-flight rows
    # survive the uvicorn shutdown.
    try:
        get_console_logger().close()
    except Exception as exc:  # noqa: BLE001 - defensive
        logger.warning("ConsoleLogger close failed during shutdown: %s", exc)
    # No HAL reads may run while the component is being removed.
    get_hal_scope_service().stop_all()
    HalPin.shutdown_component()
    logger.info("Machine backend shut down.")


# @intent:INT-0050 The machine backend creates every webgui HAL pin before ready(), then writes start values
def start_watchdog_if_available() -> None:
    """Start the jog safety watchdog (fixed timeout, not a setting)."""
    try:
        from services.motion.jog_watchdog import start_watchdog
    except ImportError:  # pragma: no cover - watchdog is optional
        return
    start_watchdog()


# @intent:INT-0050 The machine backend creates every webgui HAL pin before ready(), then writes start values
def stop_watchdog_if_running() -> None:
    """Tear the jog safety watchdog down if it is running."""
    try:
        from services.motion.jog_watchdog import stop_watchdog
    except ImportError:  # pragma: no cover
        return
    try:
        stop_watchdog()
    except Exception as exc:  # noqa: BLE001 - defensive
        logger.warning("jog_watchdog.stop_watchdog raised %s", exc)


# Initialise FastAPI app
app = FastAPI(
    title="LinuxCNC Machine Backend",
    description=(
        "Machine-coupled REST API and WebSocket interface for LinuxCNC: "
        "telemetry, state/MDI commands, jogging, program execution, "
        "tools, temperature and cameras."
    ),
    version="1.0.0",
    lifespan=lifespan,
    # Every route checks the caller's permission (core/permissions.py).
    dependencies=[Depends(make_authorize(MACHINE_ROUTES))],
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

# Hardware command failures (``hardware.Connection.errors``) carry
# their own HTTP status; answer them like an ``HTTPException``.
register_command_error_handler(app)


# Mount the two legacy flat routers.
app.include_router(BaseThreadRouter.router)
app.include_router(ServoThreadRouter.router)

# Mount the HAL pins router (the Debug page).
app.include_router(hal_router.router)
# Debug tab: live pin values + oscilloscope stream (/ws/hal-scope).
app.include_router(hal_scope_router.router)


# Mount the machine-owned per-domain routers. UI settings are not
# served here: they live in the system service (``/api/v1/settings``)
# so they stay available while this backend is offline.
for _router in _MODULE_ROUTERS:
    app.include_router(_router)

# Macros execution (the CRUD half lives in the system service).
app.include_router(macro_start_router.router)

# User M-codes (M104-M190, M180-M187).
app.include_router(mcode_router.router)
# MCU actions (reset). The MCU list rides on the base-thread snapshot.
app.include_router(mcu_router.router)
app.include_router(bed_mesh_router.router)
app.include_router(io_router.router)
app.include_router(z_tilt_router.router)
app.include_router(leds_router.router)
app.include_router(print_tuning_router.router)
# The AMS filament unit ([ams]).
app.include_router(ams_router.router)
app.include_router(calibration_router.router)
# The print statistics and the timelapses (the Files page).
app.include_router(jobs_router.router)
app.include_router(timelapse_router.router)
app.include_router(bed_check_router.router)
app.include_router(spaghetti_router.router)


# @intent:INT-0050 The machine backend creates every webgui HAL pin before ready(), then writes start values
@app.get("/", openapi_extra={"x-mcp": False})  # duplicate of the health check
def read_root():
    """Root health check endpoint."""
    return {"status": "ok", "service": "LinuxCNC UI Machine Backend"}


# @intent:INT-0050 The machine backend creates every webgui HAL pin before ready(), then writes start values
@app.get("/api/v1/health")
async def machine_health():
    """Liveness probe for the frontend's machine-online heartbeat.

    The browser can only reach this service through the ``/api`` proxy
    (dev: vite, prod: nginx), so the root ``/`` endpoint above is not
    usable as a ping target from the SPA. ``composables/useMachineOnline.ts``
    polls this route every 3 s with a 2 s ``AbortSignal.timeout``; any
    non-200 or timeout counts as "machine offline" and the UI gates all
    machine-level traffic on that verdict.

    ``async`` on purpose: it answers from the event loop, so a thread
    pool busy with slow NML calls cannot make a healthy service look
    dead — while a blocked event loop (which really breaks telemetry)
    still does. ``linuxcnc_connected`` says whether LinuxCNC's status
    buffer can be read right now, so the UI can tell "backend up,
    LinuxCNC not (yet) talking" from "fully online".
    """
    return {
        "status": "ok",
        "service": "machine",
        "linuxcnc_connected": _linuxcnc_reachable(),
        "shutting_down": _shutting_down,
    }


# @intent:INT-0050 The machine backend creates every webgui HAL pin before ready(), then writes start values
def _linuxcnc_reachable() -> bool:
    """Poll this thread's ``stat`` channel (a shared-memory read).

    Not ``is_linuxcnc_connected()``: that only means "every channel
    connected at least once", and the command channel connects lazily on
    the first command — a healthy, idle machine would report False.
    """
    stat = get_stat_channel()
    if stat is None:
        return False
    try:
        stat.poll()
    except Exception:  # noqa: BLE001 - linuxcnc.error when the task is gone
        return False
    return True


annotate_openapi(app, MACHINE_ROUTES)


if __name__ == "__main__":
    import uvicorn

    logger.info("Starting LinuxCNC background tasks...")

    setup_hal_pins()

    _reload = os.getenv("UVICORN_RELOAD", "").lower() in ("1", "true", "yes", "on")
    uvicorn.run(
        "main:app" if _reload else app,  # import-string form is only needed when reload=True
        host="0.0.0.0",
        port=8000,
        reload=_reload,
        # Camera MJPEG streams are endless responses: without a bound,
        # one open stream kept this process alive after SIGTERM, which
        # stalled LinuxCNC's own shutdown (halcmd waits for ``webgui``)
        # until the system service escalated to SIGKILL.
        timeout_graceful_shutdown=3,
    )
