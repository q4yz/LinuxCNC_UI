"""What a converted print asks to run before it starts
(`.agent/component/gcode_upload.md` § 1, ``; LINUXCNC_UI_PRESTART:``).

A slicer's start G-code homes (``G28``) and levels (``G29``); neither can
run inside a LinuxCNC program (homing needs MANUAL mode, probing MDI).
The upload moves them into the file's header line, and "Run" does them
here, in order, on a worker thread, before the program starts:

* ``home`` — the machine's ``[homing_override]`` routine, or every joint
  by ``HOME_SEQUENCE`` (``HomingRoutineService.run_blocking``);
* ``tilt`` — the file's ``Z_TILT_ADJUST`` (``[z_tilt]``);
* ``level`` — ``Z_TILT_ADJUST`` when the machine has ``[z_tilt]``, then
  ``BED_MESH_CALIBRATE`` when it has ``[bed_mesh]`` (``LevelingService``;
  a console note when it has neither);
* ``mesh`` / ``adaptive_mesh`` — the file's ``BED_MESH_CALIBRATE``
  (``ADAPTIVE=1``: only the print's area); not again after ``level``;
* ``bed=<°C>`` — the start G-code's bed temperature: reached before any
  probing (a mesh of the hot bed, as in Klipper's start G-code);

then ``AUTO_RUN``. The first failure stops it before the program starts,
logged in the console.
"""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any, Callable, List, Optional

from core.gcode_converter import read_prestart
from core.gcode_headers import prestart_bed
from exceptions import BaseAPIException, ConflictError
from hardware import get_stat_channel, linuxcnc
from hardware.Connection import execute_sync_cmd, stoppable_sequence
from services.machine.ConsoleLogger import LogLevel, get_console_logger

logger = logging.getLogger("backend.services.program.PrintStartService")

#: Enough of the file's start for the header line.
HEAD_BYTES = 4096
#: The bed is "at temperature" this close below its target (°C).
BED_TOLERANCE_C = 2.0
#: Longest wait for the bed before probing (s).
BED_TIMEOUT_S = 20 * 60.0


# @intent:INT-0069 A converted print's prestart steps run before the program starts
def prestart_steps(path: str) -> List[str]:
    """The steps the loaded file's header asks for, ``[]`` for none."""
    try:
        with Path(path).open("rb") as fp:
            return read_prestart(fp.read(HEAD_BYTES).decode("utf-8", errors="ignore"))
    except OSError:
        return []


class PrintStartService:
    def __init__(self) -> None:
        self._worker: Optional[threading.Thread] = None
        self._lock = threading.Lock()

    # @intent:INT-0069 A converted print's prestart steps run before the program starts
    def is_running(self) -> bool:
        worker = self._worker
        return worker is not None and worker.is_alive()

    # @intent:INT-0069 A converted print's prestart steps run before the program starts
    def join(self, timeout: Optional[float] = None) -> None:
        worker = self._worker
        if worker is not None:
            worker.join(timeout)

    # @intent:INT-0069 A converted print's prestart steps run before the program starts
    def start(self, steps: List[str], line_number: int = 0) -> None:
        from services.motion.HomingRoutineService import get_homing_routine_service
        from services.program.MacroExecutionService import get_macro_execution_service

        if get_macro_execution_service().is_running() or get_homing_routine_service().is_running():
            raise ConflictError("A macro or the homing routine is running.")
        with self._lock:
            if self.is_running():
                raise ConflictError("The print is already being prepared.")
            self._worker = threading.Thread(
                target=self._run, args=(list(steps), line_number), name="print-start", daemon=True
            )
            self._worker.start()

    # @intent:INT-0069 A converted print's prestart steps run before the program starts
    @stoppable_sequence()
    def _run(self, steps: List[str], line_number: int) -> None:
        console = get_console_logger()
        try:
            reason = self._prepare(steps)
        except Exception as exc:  # noqa: BLE001 - report, don't die silently
            logger.exception("Print start crashed: %s", exc)
            reason = str(exc)
        if reason is not None:
            console.log_event(f"Print not started: {reason}", level=LogLevel.ERROR, source="CMD")
            return
        try:
            from services.motion.HomingRoutineService import get_homing_routine_service

            get_homing_routine_service().require_homed()
            execute_sync_cmd("mode", 3, getattr(linuxcnc, "MODE_AUTO", 2))
            execute_sync_cmd("auto", 0, getattr(linuxcnc, "AUTO_RUN", 0), line_number)
        except BaseAPIException as exc:
            console.log_event(f"Print not started: {exc.detail}", level=LogLevel.ERROR, source="CMD")
        except Exception as exc:  # noqa: BLE001
            console.log_event(f"Print not started: {exc}", level=LogLevel.ERROR, source="CMD")

    # @intent:INT-0069 A converted print's prestart steps run before the program starts
    @staticmethod
    def _prepare(steps: List[str]) -> Optional[str]:
        from services.motion.HomingRoutineService import get_homing_routine_service
        console = get_console_logger()
        stat = get_stat_channel()
        if stat is None:
            return "LinuxCNC is not running."
        if "home" in steps:
            console.log_event("Print start: homing (the file's G28).", level=LogLevel.INFO, source="CMD")
            reason = get_homing_routine_service().run_blocking(stat)
            if reason is not None:
                return f"homing: {reason}"
        from services.motion.LevelingService import level

        bed = prestart_bed(steps)
        if bed is not None and set(steps) & {"tilt", "level", "mesh", "adaptive_mesh"}:
            reason = heat_bed(stat, bed)
            if reason is not None:
                return f"heating the bed before probing: {reason}"
        if "tilt" in steps and "level" not in steps:
            reason = level(stat, mesh_too=False, what="Z_TILT_ADJUST")
            if reason is not None:
                return f"Z_TILT_ADJUST (the file's): {reason}"
        if "level" in steps:
            reason = level(stat)
            if reason is not None:
                return f"leveling (the file's G29): {reason}"
        elif "mesh" in steps or "adaptive_mesh" in steps:
            reason = level(stat, tilt=False, adaptive="adaptive_mesh" in steps, what="BED_MESH_CALIBRATE")
            if reason is not None:
                return f"BED_MESH_CALIBRATE (the file's): {reason}"
        return None


# @intent:INT-0069 A converted print's prestart steps run before the program starts
def heat_bed(stat: Any, target: float, *, read: Optional[Callable[[], Optional[float]]] = None,
             set_target: Optional[Callable[[float], None]] = None,
             clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
             timeout: float = BED_TIMEOUT_S) -> Optional[str]:
    """Heat the bed to ``target`` and wait for it (the program's own M190
    then finds it hot); ``None`` when it is there, else the reason."""
    if read is None or set_target is None:
        from services.calibration.ProbeTempCurveService import _bed_temperature, _set_bed, bed_heater
        from services.machine.HardwareConfigService import HardwareConfigService

        payload = HardwareConfigService().load_payload()
        if bed_heater(payload) is None:
            return None  # no heated bed: nothing to wait for
        if read is None:
            read = lambda: _bed_temperature(payload)  # noqa: E731
        if set_target is None:
            set_target = lambda t: _set_bed(payload, t)  # noqa: E731
    try:
        set_target(target)
    except BaseAPIException as exc:
        return str(exc.detail)
    get_console_logger().log_event(f"Print start: heating the bed to {target:g} °C before probing.",
                                   level=LogLevel.INFO, source="CMD")
    until = clock() + timeout
    while True:
        temp = read()
        if temp is None:
            get_console_logger().log_event("Print start: the bed's temperature cannot be read; probing it as it is.",
                                           level=LogLevel.WARNING, source="CMD")
            return None
        if temp >= target - BED_TOLERANCE_C:
            return None
        stat.poll()
        if getattr(stat, "estop", False):
            return "E-stop"
        if clock() >= until:
            return f"the bed did not reach {target:g} °C in {timeout / 60:g} min (at {temp:.0f} °C)"
        sleep(1.0)


_SERVICE: Optional[PrintStartService] = None


# @intent:INT-0069 A converted print's prestart steps run before the program starts
def get_print_start_service() -> PrintStartService:
    global _SERVICE
    if _SERVICE is None:
        _SERVICE = PrintStartService()
    return _SERVICE


__all__ = ["PrintStartService", "get_print_start_service", "heat_bed", "prestart_steps"]
