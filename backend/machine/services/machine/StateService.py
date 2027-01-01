"""State module service — :class:`StateService`."""
from __future__ import annotations

import asyncio
import logging
import time
import warnings
from collections import deque
from contextlib import contextmanager, nullcontext
from typing import Iterator, List, Optional, Any, Tuple

from exceptions import ConflictError, ServiceUnavailableError

from dtos.EStopDto import EStopPin
from dtos.LinuxCNCError import now_iso
from dtos.pins.HalPin import HalDataType, HalPin
from dtos.pins.ReadWriteDynamicHalPin import ReadWriteDynamicHalPin
from dtos.pins.UnconnectedHalPin import UnconnectedHalPin
from dtos.state.MachineStateDto import MachineState
from hardware import execute_stop_cmd, execute_sync_cmd, linuxcnc, get_stat_channel, get_cmd_channel, is_linuxcnc_connected, \
    get_error_channel
from hardware.Connection import message_severity, read_error_history
from hardware.Connection.errors import CommandRejectedError, CommandStillRunningError
from models.state.StateModels import StateSnapshotResponse
from services.HalPinService import HalPinService

logger = logging.getLogger("backend.services.machine.StateService")


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class StateService(HalPinService):
    """Machine-business facade for state / mode / MDI.

    Each method is a thin wrapper over :func:`execute_sync_cmd` /
    :func:`execute_gcode` that translates the operator-facing string
    (e.g. ``"on"`` / ``"off"`` / ``"estop"``) to its NML integer
    constant before dispatching.
    """

    _STATE_CODES = {
        "on": "STATE_ON",
        "off": "STATE_OFF",
        "estop": "STATE_ESTOP",
        "estop_reset": "STATE_ESTOP_RESET",
    }
    _MODE_CODES = {
        "manual": "MODE_MANUAL",
        "auto": "MODE_AUTO",
        "mdi": "MODE_MDI",
    }

    def __init__(self):
        self._Estop: EStopPin = None
        #: (monotonic time, text) of LinuxCNC's last errors
        self._operator_errors: deque[Tuple[float, str]] = deque(maxlen=16)

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    def preload_hal_pins(self):
        self._Estop = EStopPin("estop", ReadWriteDynamicHalPin("estop", HalDataType.BIT,""))

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    def get_halpins(self) -> List[EStopPin]:
        """Returns the pre-built pin containers (mirrors ToolsService.get_halpins)."""
        if self._Estop is None:
            logging.warning("get_halpins() called before preload! Forcing late initialization.")
            self.preload_hal_pins()
        return [self._Estop]

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    @staticmethod
    def _resolve(table: dict[str, str], name: str) -> int:
        """Translate an operator-facing name to its NML integer."""
        attr = table.get(name)
        if attr is None:
            valid = ", ".join(sorted(table))
            raise ValueError(
                f"Unknown machine state / mode: {name!r}. "
                f"Expected one of: {valid}"
            )
        code = getattr(linuxcnc, attr, None)
        if code is None:
            raise RuntimeError(
                f"linuxcnc constant {attr!r} unavailable on this build"
            )
        return code

    #: E-stop reset attempts before giving up, and how long each one must
    #: hold before it counts (LinuxCNC drops back to ESTOP within a few
    #: servo cycles when ``emc-enable-in`` is low).
    ESTOP_RESET_ATTEMPTS = 3
    ESTOP_RESET_SETTLE_S = 0.4
    ESTOP_RESET_RETRY_DELAY_S = 1.0

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    def reset_estop(self) -> int:
        """Leave E-stop, retrying while the machine falls straight back.

        Remora (and any MCU wired the same way) only re-syncs its link on
        the rising edge of ``iocontrol.0.user-request-enable`` →
        ``remora.SPI-reset``. Right after LinuxCNC was stopped mid-run the
        board is often still recovering, so the first edge reads a bad
        payload, ``SPI-status`` stays low → ``emc-enable-in`` low → back
        to ESTOP, and only a second "on" worked. Each retry is a fresh
        edge after the board had time to come back. Returns the attempt
        that held; raises :class:`ConflictError` when none did.
        """
        code = self._resolve(self._STATE_CODES, "estop_reset")
        estop_code = getattr(linuxcnc, "STATE_ESTOP", 1)
        for attempt in range(1, self.ESTOP_RESET_ATTEMPTS + 1):
            execute_sync_cmd("state", 3.0, code)
            time.sleep(self.ESTOP_RESET_SETTLE_S)
            stat = self.get_polled_stat()
            if stat is None or getattr(stat, "task_state", estop_code) != estop_code:
                if attempt > 1:
                    logger.warning("E-stop reset held on attempt %d (MCU link was not ready).", attempt)
                return attempt
            logger.warning(
                "E-stop reset fell back to ESTOP (attempt %d/%d) — MCU link "
                "(e.g. remora.SPI-status) or an external E-stop not ready.",
                attempt, self.ESTOP_RESET_ATTEMPTS,
            )
            if attempt < self.ESTOP_RESET_ATTEMPTS:
                time.sleep(self.ESTOP_RESET_RETRY_DELAY_S)
        raise ConflictError(
            f"E-stop reset did not hold after {self.ESTOP_RESET_ATTEMPTS} attempts: the "
            "machine fell back to E-STOP. Check the MCU connection (Remora SPI) and any "
            "external E-stop switch, or reset the MCU."
        )

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    def set_state(self, name: str) -> None:
        if name == "estop_reset":
            self.reset_estop()
            return
        code = self._resolve(self._STATE_CODES, name)
        # "on" waits its turn; E-stop and power off never do.
        send = execute_sync_cmd if name == "on" else execute_stop_cmd
        with self._estop_pin_held() if name == "estop" else nullcontext():
            send("state", 3.0, code)
        warnings.warn(
            "StateService.set_state() is deprecated and will be removed. "
            "Use specific methods instead.",
            DeprecationWarning,
            stacklevel=2
        )
        logger.info("dispatched machine state -> %s", name)

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    def set_mode(self, name: str) -> None:
        code = self._resolve(self._MODE_CODES, name)
        execute_sync_cmd("mode", 5.0, code)
        logger.info("dispatched machine mode -> %s", name)

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    def run_mdi(self, command: str) -> None:
        """Dispatch a single MDI command.

        ``G28`` (home, Klipper's meaning: the homing routine, or the axes
        named), ``G29``, ``Z_TILT_ADJUST`` (Z tilt), ``BED_MESH_CALIBRATE``,
        ``PROBE_ACCURACY``, ``PROBE_CALIBRATE`` (with ``TESTZ`` / ``ACCEPT`` /
        ``ABORT``) and ``SET_LED`` are the UI's own —
        LinuxCNC's ``G28`` would move to a stored position instead.
        A Marlin heater / fan code is converted (``M104 S200`` ->
        ``M104 P200``): LinuxCNC runs it as a user M-code, P / Q only."""
        from services.filament.AmsService import get_ams_service

        # an AMS: T<n> / AMS_CHANGE_TOOL TOOL=<n> are tool changes (M640 P<n>)
        command = get_ams_service().translate_mdi(command)
        if get_ams_service().home_xy_first(command, lambda: self.run_mdi(command)):
            return
        if self._ui_command(command):
            return
        from core.gcode_converter import convert_mdi

        converted = convert_mdi(command)
        if converted != command:
            logger.info("MDI %r -> %r (Marlin M-code: P / Q)", command, converted)
            command = converted
        logger.info("Running MDI: %s", command)
        execute_sync_cmd("mode", 5.0, getattr(linuxcnc, "MODE_MDI", 3))
        sent = time.monotonic()
        try:
            execute_sync_cmd("mdi", 1.0, command)  # a refusal comes within the second
        except CommandStillRunningError:
            pass  # a long move, a tool change: it runs
        except CommandRejectedError as exc:
            # LinuxCNC's reason is only on its error channel
            reason = self._operator_error_since(sent)
            if reason:
                raise CommandRejectedError(reason) from exc
            raise

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    def _operator_error_since(self, since: float, wait: float = 0.5) -> str:
        """The first error LinuxCNC reported after ``since`` (``time.monotonic``),
        or "". The telemetry loop reads the channel (one reader gets each
        message), so its thread must not wait here."""
        try:
            asyncio.get_running_loop()
            wait = 0.0
        except RuntimeError:
            pass
        deadline = time.monotonic() + wait
        while True:
            reason = next((text for at, text in list(self._operator_errors) if at >= since), "")
            if reason or time.monotonic() >= deadline:
                return reason
            time.sleep(0.02)

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    @staticmethod
    def _ui_command(command: str) -> bool:
        from core.homing_routine import HomingRoutineError, parse_homing_routine
        from services.motion.HomingRoutineService import get_homing_routine_service
        from services.program.MacroExecutionService import get_macro_execution_service
        from services.motion.ZTiltService import get_z_tilt_service

        from services.io.LedService import get_led_service

        if get_led_service().run_command(command):
            return True
        from services.filament.AmsService import get_ams_service

        if get_ams_service().run_command(command):
            return True
        from services.motion import LevelingService
        from services.motion.BedMeshProbeService import get_bed_mesh_probe_service, parse_command

        from services.motion.ProbeAccuracyService import get_probe_accuracy_service
        from services.motion.ProbeAccuracyService import parse_command as parse_probe_accuracy
        from services.calibration.ProbeCalibrateService import get_probe_calibrate_service

        code = command.strip().upper()
        mesh = get_bed_mesh_probe_service()
        accuracy = get_probe_accuracy_service()
        calibrate = get_probe_calibrate_service()
        busy = (get_macro_execution_service().is_running() or get_homing_routine_service().is_running()
                or get_z_tilt_service().is_running() or mesh.is_running() or LevelingService.is_running()
                or accuracy.is_running() or calibrate.is_running())
        if calibrate.run_command(command, busy=busy):
            return True
        from services.program.PrintTuningService import get_print_tuning_service

        if get_print_tuning_service().run_command(command):
            return True
        from services.calibration.ShaperService import get_shaper_service

        if get_shaper_service().run_command(command):
            return True
        from services.calibration.ResonanceService import get_resonance_service

        if get_resonance_service().run_command(command, busy=busy):
            return True
        from services.calibration.PidCalibrateService import get_pid_calibrate_service

        if get_pid_calibrate_service().run_command(command, busy=busy):
            return True
        accuracy_request = parse_probe_accuracy(command)
        if accuracy_request is not None:
            accuracy.start(accuracy_request, busy=busy)
            return True
        if code == "G29":
            LevelingService.start(busy=busy)
            return True
        if code == "Z_TILT_ADJUST":
            get_z_tilt_service().start(busy=busy)
            return True
        profile = parse_command(command)
        if profile is not None:
            from services.motion.BedMeshProbeService import parse_adaptive

            mesh.start(profile, busy=busy, adaptive=parse_adaptive(command))
            return True
        try:
            steps = parse_homing_routine(command)
        except HomingRoutineError:
            return False  # "G28 X G0 Z5": LinuxCNC's own G28, let it answer
        if len(steps) != 1 or steps[0].kind != "home":
            return False
        routine = get_homing_routine_service()
        axes = [a.lower() for a in steps[0].axes]
        if not axes and routine.override() is not None or any(routine.applies_to(a) for a in axes):
            routine.start()
        else:
            routine.start(steps)
        return True

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    def turn_machine_on(self) -> None:
        """Powers on the machine. Fails if ESTOP is active."""
        stat = get_stat_channel()
        if stat is None:
            raise RuntimeError("Cannot turn on machine: stat channel unavailable.")
        stat.poll()
        if getattr(stat, 'task_state', 0) == getattr(linuxcnc, "STATE_ESTOP", 1):
            raise RuntimeError("Cannot turn on machine while in E-STOP.")

        execute_sync_cmd("state", 3.0, getattr(linuxcnc, "STATE_ON", 3))

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    @contextmanager
    def _estop_pin_held(self) -> Iterator[None]:
        """``webgui.estop`` too: it stops motion in HAL when LinuxCNC does
        not take the command."""
        if self._Estop is None:
            yield
            return
        self._Estop.pressed.set_value(True)
        begun = time.monotonic()
        try:
            yield
        finally:
            time.sleep(max(0.0, 0.05 - (time.monotonic() - begun)))
            self._Estop.pressed.set_value(False)

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    def trigger_estop(self) -> None:
        """Forces an immediate emergency stop."""
        with self._estop_pin_held():
            execute_stop_cmd("state", 3.0, getattr(linuxcnc, "STATE_ESTOP", 1))

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    async def activate_estop(self) -> None:

        """Critical e-stop activation — drives ``webgui.estop`` directly.

        Generates the pulse itself: assert the pin, hold it briefly,
        then reset it so it's armed for the next press. Leaving the
        reset to HAL (a held level turned into an edge by a
        `oneshot`) turned out not to be as simple as it sounds, so
        this method now owns the whole 0 -> 1 -> 0 cycle; `machine.hal`
        wires `webgui.estop` straight into `halui.estop.activate` (a
        plain passthrough, see `EstopWebguiMapper` /
        `.agent/component/estop.md`) and trusts this method to have
        already produced a clean edge.
        """
        try:
            self._Estop.pressed.set_value(True)

            await asyncio.sleep(0.05)

            # Reset the pin so it is armed for the next time
            self._Estop.pressed.set_value(False)
        except Exception as e:
            raise ServiceUnavailableError(f"HAL unreachable — cannot set webgui.estop: {e}")

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    def get_state(self) -> MachineState:
        """Translate the linuxcnc stat triple into a clean MachineState."""
        stat = get_stat_channel()
        if stat is None:
            return MachineState.OFFLINE

        try:
            stat.poll()
            task_state = getattr(stat, "task_state", 0)
            estop = getattr(stat, "estop", 0)
            interp_state = getattr(stat, "interp_state", 0)
        except Exception as exc:  # noqa: BLE001 - defensive, see docstring
            logger.debug("StateService.get_state poll failed: %s", exc)
            return MachineState.OFFLINE

        if estop == 1 or task_state == getattr(linuxcnc, "STATE_ESTOP", 1):
            return MachineState.ESTOP

        if task_state in (
            getattr(linuxcnc, "STATE_OFF", 3),
            getattr(linuxcnc, "STATE_ESTOP_RESET", 2),
        ):
            return MachineState.POWER_OFF

        if task_state == getattr(linuxcnc, "STATE_ON", 4):
            if interp_state == getattr(linuxcnc, "INTERP_PAUSED", 3):
                return MachineState.PAUSED
            if interp_state in (
                getattr(linuxcnc, "INTERP_READING", 2),
                getattr(linuxcnc, "INTERP_WAITING", 4),
            ):
                return MachineState.RUNNING
            from services.program.loaded_program import loaded_file

            if loaded_file(stat):  # EmptyProgram.ngc is "no file"
                return MachineState.LOADED
            return MachineState.IDLE

        return MachineState.FAILURE

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    def get_state_snapshot(self) -> StateSnapshotResponse:
        """Return a strictly-typed snapshot of the current machine state."""
        empty_defaults = {
            "state": MachineState.OFFLINE,
            "raw_task_state": 0,
            "raw_estop": 0,
            "raw_interp_state": 0,
            "file": "",
            "homed": [0, 0, 0],
        }

        stat = get_stat_channel()
        if stat is None:
            return StateSnapshotResponse(**empty_defaults)

        try:
            stat.poll()
            return StateSnapshotResponse(
                state=self.get_state(),
                raw_task_state=int(getattr(stat, "task_state", 0)),
                raw_estop=int(getattr(stat, "estop", 0)),
                raw_interp_state=int(getattr(stat, "interp_state", 0)),
                file=_loaded_file(stat),
                homed=list(getattr(stat, "homed", [0, 0, 0]))
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("StateService.get_state_snapshot failed: %s", exc)
            return StateSnapshotResponse(**empty_defaults)

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    def get_machine_stat(self):
        warnings.warn(
            "StateService.get_machine_stat() is deprecated "
            "and will be removed — use get_state_snapshot() instead.",
            DeprecationWarning,
            stacklevel=2
        )
        return get_stat_channel()

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    def get_machine_cmd(self):
        warnings.warn(
            "StateService.get_machine_cmd() is deprecated "
            "and will be removed — dispatch helpers in this facade "
            "are the supported entry point.",
            DeprecationWarning,
            stacklevel=2
        )
        return get_cmd_channel()

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    def get_machine_error(self):
        warnings.warn(
            "StateService.get_machine_error() is deprecated "
            "and will be removed — error-channel handling will move "
            "to its own facade.",
            DeprecationWarning,
            stacklevel=2
        )
        return get_error_channel()

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    def is_linuxcnc_connected(self) -> bool:
        warnings.warn(
            "StateService.is_linuxcnc_connected() is "
            "deprecated and will be removed — the offline branch "
            "is exposed through get_state() == MachineState.OFFLINE.",
            DeprecationWarning,
            stacklevel=2
        )
        return is_linuxcnc_connected()

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    def get_polled_stat(self) -> Optional[Any]:
        """Safely poll and return the raw stat object, suppressing transient OS errors."""
        stat = get_stat_channel()
        if not stat:
            return None
        try:
            stat.poll()
            return stat
        except (OSError, RuntimeError) as exc:
            logger.debug("stat.poll() failed (%s); returning unpolled/None", exc)
            return None

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    def drain_new_errors(self, limit: int = 256) -> List[Tuple[int, str]]:
        """Safely drain pending events from the error channel up to a limit."""
        err_ch = get_error_channel()
        if not err_ch:
            return []

        pending: List[Tuple[int, str]] = []
        try:
            while len(pending) < limit:
                entry = err_ch.poll()
                if entry is None:
                    break
                pending.append(entry)

            if len(pending) == limit:
                logger.warning("error_channel drained %d events (cap reached).", limit)

        except (OSError, RuntimeError) as exc:
            logger.debug("error_channel.poll() iteration raised %s", exc)

        now = time.monotonic()
        self._operator_errors.extend(
            (now, str(text).strip()) for kind, text in pending if message_severity(int(kind)) == "error")

        return pending

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    def record_error_to_mock(self, kind: int, text: str) -> None:
        """Mirror an error to the mock's bounded history (no-op on real hardware)."""
        stat = get_stat_channel()
        if not stat:
            return

        push_error = getattr(stat, "push_error", None)
        if callable(push_error):
            try:
                push_error(text=text, kind=kind, time=now_iso())
            except TypeError:
                # Legacy positional signature fallback
                push_error(kind, text, now_iso())
            except Exception as exc:  # noqa: BLE001
                logger.debug("push_error mirror failed: %s", exc)

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    def get_error_history(self) -> List[Any]:
        """Fetch the full error history buffer.

        Entries that carry a ``kind`` (the mock's ``{kind, text, time}``
        dicts) get their ``severity`` stamped here, so a replayed
        ``(MSG, ...)`` shows as info after a reconnect too. Bare strings
        (real ``stat.errors``) have no kind and stay errors.
        """
        return [
            {**entry, "severity": message_severity(int(entry.get("kind") or 0))}
            if isinstance(entry, dict) else entry
            for entry in read_error_history()
        ]




_state_service: Optional[StateService] = None


# @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
def _loaded_file(stat) -> str:
    from services.program.loaded_program import loaded_file

    return loaded_file(stat)


# @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
def get_state_service() -> StateService:
    """Lazy module-level singleton (state / mode / MDI facade)."""
    global _state_service
    if _state_service is None:
        _state_service = StateService()
    return _state_service


__all__ = [
    "MachineState",
    "StateSnapshotResponse",
    "StateService",
    "get_state_service",
]