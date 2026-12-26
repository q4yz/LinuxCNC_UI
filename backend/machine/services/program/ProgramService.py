"""Program module service — :class:`ProgramService`.

This is the canonical home for the program-lifecycle facade that
used to live on ``backend.services.machine_service.MachineControlService`.
The HTTP edge (``backend/modules/program/router.py``) is a thin
wrapper around :func:`get_program_lifecycle_service`; this module
owns the G-code program lifecycle (load / unload / start / stop /
pause / resume / progress).

Its :class:`ProgramProgressResponse` lives in
``models/program/ProgramModels.py``.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Optional

from dtos.PauseInspect import PauseInspectPin
from dtos.pins.HalPin import HalDataType
from dtos.pins.ReadWriteDynamicHalPin import ReadWriteDynamicHalPin
from hardware.Connection import execute_stop_cmd, execute_sync_cmd, linuxcnc, get_stat_channel, get_cmd_channel
from models.program.ProgramModels import ProgramProgressResponse
from services.program.line_count_cache import lookup as lookup_line_count
from services.HalPinService import HalPinService

logger = logging.getLogger("backend.services.program.ProgramService")


class ProgramService(HalPinService):
    """G-code program lifecycle facade.

    Owns the canonical two-step program lifecycle:

    1. ``load_program`` calls ``command.program_open(path)`` which
       sets ``stat.file`` while leaving ``interp_state`` at
       ``INTERP_IDLE``. ``program_open`` is asynchronous on real
       LinuxCNC — the service polls ``stat.file`` until it matches
       the requested path, raising ``TimeoutError`` if the load
       does not land within :attr:`LOAD_TIMEOUT_S`.
    2. ``start_program`` calls ``auto(AUTO_RUN, line)`` which flips
       ``interp_state`` to ``INTERP_READING``. The endpoint refuses
       with ``RuntimeError`` when no file has been loaded.
    """

    LOAD_TIMEOUT_S = 5.0

    def __init__(self) -> None:
        self._PauseInspect: Optional[PauseInspectPin] = None

    # @intent:INT-0066 The program lifecycle and its progress are owned by ProgramService
    def preload_hal_pins(self) -> None:
        self._PauseInspect = PauseInspectPin(
            "pause_inspect",
            # A bare on/off toggle — the actual lift distance is
            # configured once via `axis.z.eoffset-scale` in
            # `webgui_connections.hal` (1 count = `eoffset-scale` mm),
            # not sent from Python, so this pin only ever carries 0/1.
            ReadWriteDynamicHalPin(
                "inspect-z-lift", HalDataType.BIT,
                "Pause & Inspect: engages the Z-axis eoffset lift",
            ),
            ReadWriteDynamicHalPin(
                "inspect-spindle-inhibit", HalDataType.BIT,
                "Pause & Inspect: inhibits the spindle while active",
            ),
        )

    # @intent:INT-0066 The program lifecycle and its progress are owned by ProgramService
    def _pause_inspect_pins(self) -> PauseInspectPin:
        """Lazily initializes the pin container (mirrors StateService.get_halpins)."""
        if self._PauseInspect is None:
            logger.warning("Pause & Inspect pins used before preload! Forcing late initialization.")
            self.preload_hal_pins()
        return self._PauseInspect

    # @intent:INT-0066 The program lifecycle and its progress are owned by ProgramService
    def _is_program_loaded(self) -> bool:
        """Helper to safely check if the interpreter has a file loaded."""
        stat = get_stat_channel()
        if not stat:
            return False
        if hasattr(stat, 'poll'):
            stat.poll()
        from services.program.loaded_program import loaded_file

        return bool(loaded_file(stat))  # EmptyProgram.ngc is "no program"

    # @intent:INT-0066 The program lifecycle and its progress are owned by ProgramService
    def _await_load(self, target_path: str) -> None:
        """Polls LinuxCNC memory until the file pointer matches the target."""
        deadline = time.monotonic() + self.LOAD_TIMEOUT_S
        while True:
            stat = get_stat_channel()
            if stat:
                if hasattr(stat, 'poll'):
                    stat.poll()
                current = str(getattr(stat, "file", "") or "")
                if current == target_path:
                    return

            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"LinuxCNC did not load '{target_path}' within {self.LOAD_TIMEOUT_S}s"
                )
            time.sleep(0.05)

    # @intent:INT-0066 The program lifecycle and its progress are owned by ProgramService
    def load_program(self, file_path: str) -> None:
        execute_sync_cmd("program_open", self.LOAD_TIMEOUT_S, file_path)
        self._await_load(file_path)


    # @intent:INT-0066 The program lifecycle and its progress are owned by ProgramService
    def start_program(self, line_number: int = 0) -> None:
        if not self._is_program_loaded():
            raise RuntimeError("No program loaded. Load a file before starting.")
        # A converted print's G28 / G29 run first (its header line), then
        # the program — on a worker; this returns at once.
        from services.program.JobTracker import get_job_tracker
        from services.program.PrintStartService import get_print_start_service, prestart_steps
        from services.program.loaded_program import loaded_file

        stat = get_stat_channel()
        self._require_velocity_extrusion(loaded_file(stat))
        job = get_job_tracker()
        # one job from here until the program has ended: the UI shows
        # Running and this file, its homing / levelling included
        job.start(loaded_file(stat), str(getattr(stat, "file", "") or "") or None)
        try:
            steps = prestart_steps(str(getattr(stat, "file", "") or "")) if stat is not None and line_number == 0 else []
            if steps:
                get_print_start_service().start(steps, line_number)
                return
            # A machine with a homing routine runs NO_FORCE_HOMING = 1, so
            # LinuxCNC itself would start an unhomed program.
            from services.motion.HomingRoutineService import get_homing_routine_service

            get_homing_routine_service().require_homed()

            execute_sync_cmd("mode", 3, getattr(linuxcnc, "MODE_AUTO", 2))
            execute_sync_cmd("auto", 0, getattr(linuxcnc, "AUTO_RUN", 0), line_number)
        except Exception:
            job.stop()
            raise

    # @intent:INT-0066 The program lifecycle and its progress are owned by ProgramService
    @staticmethod
    def _require_velocity_extrusion(path: str) -> None:
        """A file converted for velocity extrusion (``VE_MARKER``) moves the
        extruder only through the extruder component's ``ve-ratio``: on a
        machine whose HAL / component predates it nothing would extrude.
        Refuse to start it then."""
        from core.velocity_extrusion import VE_MARKER
        from hardware.Connection import read_hal_pin
        from models.machineconfig.HardwareRecords import HardwareRecords
        from services.machine.HardwareConfigService import HardwareConfigService

        try:
            with open(path, encoding="utf-8", errors="ignore") as fp:
                head = "".join(fp.readline() for _ in range(8))
        except OSError:
            return
        if VE_MARKER not in head:
            return
        tools = HardwareRecords.tools(HardwareConfigService().load_payload())
        if any(read_hal_pin(f"extruder-{t.id}.ve-ratio") is not None for t in tools if t.type == "extruder"):
            return
        raise RuntimeError(
            "This file was converted for velocity extrusion, but the machine's HAL does not have it: "
            "update the HAL components (install_hal_components.sh), regenerate the machine and restart LinuxCNC."
        )

    # @intent:INT-0066 The program lifecycle and its progress are owned by ProgramService
    def stop_program(self) -> None:
        from services.program.JobTracker import get_job_tracker

        get_job_tracker().stop()
        execute_stop_cmd("abort")

    # @intent:INT-0066 The program lifecycle and its progress are owned by ProgramService
    def pause_program(self) -> None:
        execute_stop_cmd("auto", 0, getattr(linuxcnc, "AUTO_PAUSE", 1))

    # @intent:INT-0066 The program lifecycle and its progress are owned by ProgramService
    def pause_inspect(self) -> None:
        """Lift the tool clear of the work and inhibit the spindle.

        Separate from :meth:`pause_program` — a plain Pause only halts
        motion (LinuxCNC's own ``AUTO_PAUSE``), the operator opts into
        this on top of that when they actually want to look at the
        cut. Drives ``webgui.inspect-z-lift``/``webgui.inspect-
        spindle-inhibit`` straight into ``axis.z.eoffset-counts`` /
        ``motion.spindle-inhibit`` (see ``PauseInspectWebguiMapper``) —
        the trajectory planner stays in sync with the interpreter the
        whole time, unlike an M5-via-MDI spindle stop.
        """
        pins = self._pause_inspect_pins()
        pins.inspect_z_lift.set_value(True)
        pins.inspect_spindle_inhibit.set_value(True)

    # @intent:INT-0066 The program lifecycle and its progress are owned by ProgramService
    async def resume_program(self) -> None:
        """Reverse :meth:`pause_inspect`, then resume the program.

        Spindle inhibit is released first and given 2.5s to spin back
        up to speed before the Z lift is cleared, so the tool never
        re-enters the cut before the spindle is back at speed; the Z
        lift then gets 0.5s to retract before ``AUTO_RESUME`` restarts
        motion. A no-op (aside from ``AUTO_RESUME`` itself) if
        :meth:`pause_inspect` was never engaged, since both pins are
        already False.
        """

        pins = self._pause_inspect_pins()

        if pins.inspect_spindle_inhibit.get_value() or pins.inspect_z_lift.get_value():
            pins.inspect_spindle_inhibit.set_value(False)
            await asyncio.sleep(2.5)
            pins.inspect_z_lift.set_value(False)
            await asyncio.sleep(0.5)

        await asyncio.to_thread(execute_sync_cmd, "auto", 0, getattr(linuxcnc, "AUTO_RESUME", 2))

    # @intent:INT-0066 The program lifecycle and its progress are owned by ProgramService
    def progress_program(self, stat=None) -> ProgramProgressResponse:
        stat = get_stat_channel()

        if stat is None:
            return ProgramProgressResponse(
                current_line=0,
                motion_line=0,
                total_lines=0,
                file="",
                interp_state=int(getattr(linuxcnc, "INTERP_IDLE", 1)),
            )

        poll = getattr(stat, "poll", None)
        if callable(poll):
            poll()

        from services.program.loaded_program import loaded_file

        file_path = loaded_file(stat)  # "" for EmptyProgram.ngc: idle, no file
        current_line = int(getattr(stat, "current_line", 0) or 0)
        motion_line = int(getattr(stat, "motion_line", 0) or 0)
        interp_state = int(
            getattr(stat, "interp_state", getattr(linuxcnc, "INTERP_IDLE", 1))
            or getattr(linuxcnc, "INTERP_IDLE", 1)
        )

        return ProgramProgressResponse(
            current_line=max(0, current_line),
            motion_line=max(0, motion_line),
            total_lines=max(0, lookup_line_count(file_path)),
            file=file_path,
            interp_state=interp_state,
        )


_program_lifecycle_service: Optional[ProgramService] = None


# @intent:INT-0066 The program lifecycle and its progress are owned by ProgramService
def get_program_lifecycle_service() -> ProgramService:
    """Lazy module-level singleton (program lifecycle facade).

    Named ``get_program_lifecycle_service`` (not ``get_program_service``)
    to avoid collision with
    :func:`services.domain_file_services.get_program_service` — the
    filesystem-level ``ProgramFileService`` already owns that name.
    """
    global _program_lifecycle_service
    if _program_lifecycle_service is None:
        _program_lifecycle_service = ProgramService()
    return _program_lifecycle_service


__all__ = [

    "ProgramService",
    "get_program_lifecycle_service",
]