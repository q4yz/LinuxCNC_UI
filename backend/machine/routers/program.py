"""Program lifecycle HTTP router.

Hosts the program endpoints that used to live in
``routers/machine.py`` (run / stop / pause / resume / parse / load).
The router is mounted by the registry under
``/api/v1/modules/program``.

The lifecycle mirrors LinuxCNC's canonical two-step flow:

1. ``POST /load {filename}`` calls ``command.program_open(path)``
   which sets ``stat.file`` while leaving ``interp_state`` at
   ``INTERP_IDLE``. The "loaded" state is implicit (file is set,
   interpreter is idle) — see :func:`hardware.linuxcnc_mock.is_program_loaded`
   for the predicate and ``hardware.connection.get_machine_stat``
   for the canonical read surface.

   On real LinuxCNC ``program_open`` is asynchronous: the call
   returns immediately but the interpreter needs a few NML ticks
   to actually populate ``stat.file``. We therefore pass a non-zero
   ``cmd_timeout`` to :func:`hardware.connection.execute_sync_cmd`
   (so ``wait_complete`` blocks until the command is processed) and
   additionally poll ``stat.file`` until it matches the requested
   path — the same pattern the upstream LinuxCNC Python example
   documents. If the file does not appear within the budget we
   raise ``504 Gateway Timeout`` so the operator knows the load
   never landed.
2. ``POST /run`` calls ``auto(AUTO_RUN, line)`` which flips
   ``interp_state`` to ``INTERP_READING``. The endpoint refuses
   with ``409 Conflict`` when no file has been loaded so the
   frontend cannot accidentally start the interpreter on an empty
   program.

The dedicated UI for this module lands in Phase 3 per the roadmap;
this router is the contract that backs the dashboard widget's
"Loaded" branch.
"""
from __future__ import annotations

import logging
import time

from fastapi import APIRouter, HTTPException

from domain_file_services import get_program_service
from services.program.line_count_cache import (
    count_lines,
    register as register_line_count,
    unregister_all as clear_line_count_cache,
)
from services.program.ProgramService import get_program_lifecycle_service
from models.program.ProgramModels import (
    LoadProgramRequest,
    ParseResponse,
    StatusResponse,
)

logger = logging.getLogger("backend.program_service")


router = APIRouter(
    prefix="/api/v1/modules/program",
    tags=["modules:program"],
)

@router.post(
    "/load",
    response_model=StatusResponse,
    operation_id="loadProgram",
)
# @intent:INT-0047 Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table
def load_program(payload: LoadProgramRequest):
    service = get_program_service()

    try:
        target = service.safe_join(payload.filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if not target.exists():
        raise HTTPException(status_code=404, detail="G-code file not found.")

    try:
        get_program_lifecycle_service().load_program(str(target))
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail=str(exc))

    register_line_count(str(target), count_lines(str(target)))
    # a new program: every object prints again
    from services.program.PrintTuningService import get_print_tuning_service

    get_print_tuning_service().reset_objects()
    return StatusResponse(status="success")


@router.post(
    "/run",
    response_model=StatusResponse,
    operation_id="runProgram",
)
# @intent:INT-0047 Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table
def run_program(line_number: int = 0):
    try:
        get_program_lifecycle_service().start_program(line_number)
        return StatusResponse(status="success")
    except RuntimeError as exc:
        # Translate the service's pure python error to HTTP 409 Conflict
        raise HTTPException(status_code=409, detail=str(exc))


@router.post(
    "/run_powered",
    response_model=StatusResponse,
    operation_id="runProgramPowered",
    summary="Power on, run, power off when it ends",
    description=(
        "Release the E-stop and switch the machine on (when it is not on), start the loaded "
        "program like /run, and switch the machine off once the job ended (finished, stopped "
        "or failed). The slicer's 'Upload and print' uses it when Settings -> Slicer allows."
    ),
    responses={409: {"description": "The E-stop did not release, or the program cannot start."}},
)
# @intent:INT-0047 Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table
def run_program_powered(line_number: int = 0):
    from services.program.JobPowerService import get_job_power_service

    try:
        get_job_power_service().run_powered(line_number)
        return StatusResponse(status="success")
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.post(
    "/stop",
    response_model=StatusResponse,
    operation_id="stopProgram",
)
# @intent:INT-0047 Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table
def stop_program():
    get_program_lifecycle_service().stop_program()
    return StatusResponse(status="success")


@router.post(
    "/unload",
    response_model=StatusResponse,
    operation_id="unloadProgram",
)
# @intent:INT-0047 Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table
def unload_program():
    # A valid empty program, written if missing or broken (an empty file:
    # "File ended with no percent sign", then "can't open").
    target = get_program_service().ensure_empty_program()

    try:
        get_program_lifecycle_service().load_program(str(target))
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail=str(exc))

    clear_line_count_cache()
    return StatusResponse(status="success")


@router.post(
    "/pause",
    response_model=StatusResponse,
    operation_id="pauseProgram",
)
# @intent:INT-0047 Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table
def pause_program():
    get_program_lifecycle_service().pause_program()
    return StatusResponse(status="success")


@router.post(
    "/pause_inspect",
    response_model=StatusResponse,
    operation_id="pauseInspect",
)
# @intent:INT-0047 Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table
def pause_inspect():
    """Lift the tool clear of the work and inhibit the spindle.

    A separate, explicit action on top of a plain ``/pause`` — see
    ``ProgramService.pause_inspect``.
    """
    get_program_lifecycle_service().pause_inspect()
    return StatusResponse(status="success")


@router.post(
    "/resume",
    response_model=StatusResponse,
    operation_id="resumeProgram",
)
# @intent:INT-0047 Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table
async def resume_program():
    """Reverses ``pause_inspect`` (if engaged) before resuming motion.

    ``ProgramService.resume_program`` is ``async`` — it awaits real
    delays between clearing the spindle inhibit and the Z lift (see
    its docstring) — so this handler must be ``async`` and ``await``
    it too, exactly like ``/estop/activate`` in ``routers/state.py``:
    a bare unawaited call would only construct the coroutine without
    ever running its body.
    """
    await get_program_lifecycle_service().resume_program()
    return StatusResponse(status="success")

@router.post(
    "/parse",
    summary="Trigger Parser",
    description=(
        "Manually trigger the Klipper-to-LinuxCNC configuration "
        "parser."
    ),
    operation_id="triggerParser",
    response_model=ParseResponse,
)
# @intent:INT-0047 Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table
def trigger_parser() -> ParseResponse:
    """Trigger the parser (mocked as a 1 s delay in v1)."""
    logger.info("Triggering Klipper-to-LinuxCNC parser...")
    time.sleep(1)  # mock delay
    return ParseResponse(status="success", message="Parsing complete")

__all__ = [
    "router",
    "run_program",
    "stop_program",
    "unload_program",
    "pause_program",
    "pause_inspect",
    "resume_program",
    "trigger_parser",
    "load_program",
    "StatusResponse",
    "ParseResponse",
    "LoadProgramRequest",
]
