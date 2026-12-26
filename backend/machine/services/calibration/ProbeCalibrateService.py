"""``PROBE_CALIBRATE`` — Klipper's paper test for ``[probe] z_offset``.

1. ``PROBE_CALIBRATE [SPEED=5]`` (MDI): probe the bed at the current X, Y,
   lift 5 mm, move the nozzle over the spot the probe touched (``x_offset``,
   ``y_offset``) and lower it back to the probe's trigger height.
2. Lower the nozzle until a sheet of paper just drags: the Z jog buttons
   or ``TESTZ Z=-0.1`` (relative, mm; ``TESTZ Z=0.05`` back up). Each
   ``TESTZ`` logs the ``z_offset`` the nozzle's height would give.
3. ``ACCEPT``: ``z_offset = trigger Z - nozzle Z``, logged under INFO, to
   put into the machine's ``.cfg`` (``[probe] z_offset``). ``ABORT`` ends
   the test without a value.

Bed mesh compensation is switched off for the test (its Z offset would
move the nozzle with X, Y). Z must be homed.
"""
from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from typing import Any, Callable, Optional

from exceptions import BadRequestError, ConflictError
from hardware import get_stat_channel
from hardware.Connection import stoppable_sequence
from services.machine.ConsoleLogger import LogLevel, get_console_logger
from services.machine.HardwareConfigService import HardwareConfigService
from services.motion.Probing import (
    LIMIT_MARGIN_MM,
    ProbeError,
    ProbeLatch,
    ProbeOffsets,
    ProbeSettings,
    mdi,
    probe_down,
    wait_eoffset,
)

logger = logging.getLogger("backend.services.calibration.ProbeCalibrateService")

COMMAND = "PROBE_CALIBRATE"
#: The lift between the probe's trigger and the move over the spot.
LIFT_MM = 5.0
#: The largest single ``TESTZ`` step.
MAX_TESTZ_MM = 5.0
_PARAM = re.compile(r"([A-Za-z_]+)\s*=\s*(\S+)")


class ProbeCalibrateError(RuntimeError):
    """Why the test stopped."""


@dataclass(frozen=True)
class Session:
    #: Machine Z (nozzle) when the probe triggered.
    trigger_z: float
    offsets: ProbeOffsets
    #: Whether bed mesh compensation was on before the test (restored on ACCEPT/ABORT).
    was_mesh_on: bool = False

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def z_offset(self, nozzle_z: float) -> float:
        return self.trigger_z - nozzle_z


# @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
def _words(line: str) -> tuple[str, dict[str, str]]:
    text = line.split(";", 1)[0].strip()
    head = text.split(None, 1)[0].upper() if text else ""
    return head, {k.upper(): v for k, v in _PARAM.findall(text[len(head):])}


# @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
def _number(command: str, params: dict[str, str], key: str, default: Optional[float] = None) -> float:
    raw = params.get(key)
    if raw is None:
        if default is None:
            raise BadRequestError(f"{command}: {key}=<mm> is missing.")
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise BadRequestError(f"{command}: {key}={raw} is not a number.") from exc


class ProbeCalibrateService:
    def __init__(self, config: Optional[HardwareConfigService] = None) -> None:
        from services.motion.ProbeAccuracyService import ProbeAccuracyService

        self._config = config or HardwareConfigService()
        # the machine checks, the probe's lowest Z, the commanded Z
        self._checks = ProbeAccuracyService(self._config)
        self._lock = threading.Lock()
        self._worker: Optional[threading.Thread] = None
        self.session: Optional[Session] = None
        self.last_z_offset: Optional[float] = None
        #: Counts the ACCEPTs that saved a z_offset (the guided temperature
        #: curve waits for the next one).
        self.accepted = 0

    # -- MDI ----------------------------------------------------------- #

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def is_running(self) -> bool:
        worker = self._worker
        return worker is not None and worker.is_alive()

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def join(self, timeout: Optional[float] = None) -> None:
        worker = self._worker
        if worker is not None:
            worker.join(timeout)

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def run_command(self, line: str, busy: bool = False) -> bool:
        """``PROBE_CALIBRATE`` / ``TESTZ`` / ``ACCEPT`` / ``ABORT`` from MDI:
        ``True`` when it was one (the moves run on a worker thread)."""
        head, params = _words(line)
        if head == COMMAND:
            speed = _number(COMMAND, params, "SPEED", 5.0)
            if speed <= 0:
                raise BadRequestError(f"{COMMAND}: SPEED must be above 0.")
            stat = get_stat_channel()
            self._checks._check_machine(stat, COMMAND)
            self._spawn(busy, lambda: self.start(stat, speed))
            return True
        if head not in ("TESTZ", "ACCEPT", "ABORT"):
            return False
        if self.session is None:
            if head == "ABORT":
                return False  # not ours: nothing to abort here
            raise BadRequestError(f"{head}: no {COMMAND} is running — start one first.")
        if head == "TESTZ":
            delta = _number("TESTZ", params, "Z")
            if not 0 < abs(delta) <= MAX_TESTZ_MM:
                raise BadRequestError(f"TESTZ: Z must be a step of up to ±{MAX_TESTZ_MM:g} mm (not 0).")
            stat = get_stat_channel()
            self._spawn(False, lambda: self.testz(stat, delta))
        elif head == "ACCEPT":
            self.accept(get_stat_channel())
        else:
            self.abort()
        return True

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def _spawn(self, busy: bool, work: Callable[[], Any]) -> None:
        if busy:
            raise ConflictError("A macro, the homing routine or probing is running.")
        with self._lock:
            if self.is_running():
                raise ConflictError(f"{COMMAND} is still moving.")
            self._worker = threading.Thread(target=self._run_worker, args=(work,), name="probe-calibrate",
                                            daemon=True)
            self._worker.start()

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    @stoppable_sequence()
    def _run_worker(self, work: Callable[[], Any]) -> None:
        try:
            work()
        except (ProbeCalibrateError, BadRequestError) as exc:
            self.session = None
            detail = getattr(exc, "detail", None) or exc
            get_console_logger().log_event(f"{COMMAND} aborted: {detail}", level=LogLevel.ERROR, source="CMD")
        except Exception as exc:  # noqa: BLE001 - report, don't die silently
            self.session = None
            logger.exception("%s crashed: %s", COMMAND, exc)
            get_console_logger().log_event(f"{COMMAND} aborted: {exc}", level=LogLevel.ERROR, source="CMD")

    # -- the steps (on the calling thread) ------------------------------ #

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def start(self, stat: Any, speed: float = 5.0) -> Session:
        """Probe, lift, move the nozzle over the spot, lower it to the
        trigger height; the session waits for ``TESTZ`` / ``ACCEPT``."""
        self.session = None
        self._checks._check_machine(stat, COMMAND)
        console = get_console_logger()
        payload = self._config.load_payload()
        offsets = ProbeOffsets.from_payload(payload)
        bottom = self._checks._probe_bottom()
        self._reset_live_z_offset(console)
        self._clear_work_z_offset(stat, console)
        was_mesh_on = self._compensation_off(console)
        stat.poll()
        start_z = self._checks._commanded_z(stat)
        if start_z <= bottom + LIMIT_MARGIN_MM:
            if was_mesh_on:
                self._compensation_on()
            raise ProbeCalibrateError(f"Z{start_z:g} is not above the lowest Z{bottom:g} — move Z up first.")
        try:
            trigger_z = probe_down(stat, start_z, bottom, speed, settings=ProbeSettings.from_payload(payload),
                                   latch=ProbeLatch.from_payload(payload)).z
            # to the trigger height above the spot the probe touched (absolute:
            # the machine stopped below the trigger)
            mdi(stat, f"G53 G0 Z{trigger_z + LIFT_MM:.4f}")
            if offsets.x or offsets.y:
                mdi(stat, "G91")
                mdi(stat, f"G0 X{offsets.x:.4f} Y{offsets.y:.4f}")
                mdi(stat, "G90")
            mdi(stat, f"G53 G0 Z{trigger_z:.4f}")
        except ProbeError as exc:
            if was_mesh_on:
                self._compensation_on()
            raise ProbeCalibrateError(str(exc)) from exc
        finally:
            try:
                mdi(stat, "G90")
            except ProbeError:
                pass
        self.session = Session(trigger_z, offsets, was_mesh_on=was_mesh_on)
        console.log_event(
            f"{COMMAND}: the probe triggered at Z {trigger_z:.4f}; the nozzle is over that spot at the same height. "
            "Lower it with the Z jog or TESTZ Z=-0.1 until a sheet of paper just drags, then ACCEPT (ABORT cancels).",
            level=LogLevel.INFO, source="CMD",
        )
        return self.session

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def testz(self, stat: Any, delta: float) -> float:
        """Move the nozzle ``delta`` mm in Z; the ``z_offset`` it gives."""
        session = self._require_session()
        try:
            mdi(stat, "G91")
            mdi(stat, f"G0 Z{delta:.4f}")
        except ProbeError as exc:
            raise ProbeCalibrateError(str(exc)) from exc
        finally:
            try:
                mdi(stat, "G90")
            except ProbeError:
                pass
        stat.poll()
        nozzle_z = self._checks._commanded_z(stat)
        z_offset = session.z_offset(nozzle_z)
        get_console_logger().log_event(
            f"TESTZ: nozzle at Z {nozzle_z:.4f} -> z_offset {z_offset:.4f} (ACCEPT keeps it).",
            level=LogLevel.INFO, source="CMD",
        )
        return z_offset

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def accept(self, stat: Any) -> float:
        session = self._require_session()
        if self.is_running():
            raise ConflictError(f"{COMMAND} is still moving — ACCEPT once it stopped.")
        stat.poll()
        nozzle_z = self._checks._commanded_z(stat)
        z_offset = session.z_offset(nozzle_z)
        self.session = None
        self.last_z_offset = z_offset
        console = get_console_logger()
        if z_offset <= 0:
            if session.was_mesh_on:
                self._compensation_on()
            console.log_event(
                f"{COMMAND}: the nozzle (Z {nozzle_z:.4f}) is not below the trigger height (Z "
                f"{session.trigger_z:.4f}): z_offset {z_offset:.4f} — the nozzle must touch the bed after the probe.",
                level=LogLevel.ERROR, source="CMD",
            )
            return z_offset
        from core.bed_mesh_file import shift_active_mesh
        from domain_file_services import paths
        from services.calibration.CalibrationService import record_probe_z_offset
        from services.motion.BedMeshLoader import get_bed_mesh_loader
        from services.motion.Probing import bed_temperature

        payload = self._config.load_payload()
        old_z_offset = float((payload.get("probe") or {}).get("z_offset") or 0.0)
        bed_temp = bed_temperature(payload)
        curve = record_probe_z_offset(z_offset, bed_temp)
        self._reset_live_z_offset(console)
        mesh_cfg = payload.get("bed_mesh")
        absolute_mesh = isinstance(mesh_cfg, dict) and not mesh_cfg.get("zero_reference_position")
        mesh_shifted = False
        if absolute_mesh:
            mesh_shifted = shift_active_mesh(paths.BED_MESHES_DIR, paths.ACTIVE_BED_MESH_FILE,
                                             old_z_offset - z_offset)
            if mesh_shifted:
                try:
                    get_bed_mesh_loader().check_once()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("ProbeCalibrateService: bed mesh reload skipped: %s", exc)
        if session.was_mesh_on or mesh_shifted:
            self._compensation_on()
        self.accepted += 1
        homes_on_probe = isinstance(payload.get("z_virtual_endstop"), dict)
        at = f" at bed {bed_temp:.1f} °C" if bed_temp is not None else ""
        if mesh_shifted:
            note = (f" (Z reads {nozzle_z:+.3f} until LinuxCNC restarts; active bed mesh already compensates for printing now)"
                    if homes_on_probe and abs(nozzle_z) > 1e-3 else "")
            tail = f" — saved to calibration.ini, active bed mesh updated, ready to print{note}."
            level = LogLevel.INFO
        elif homes_on_probe and not absolute_mesh:
            tail = (f" — saved to calibration.ini; restart LinuxCNC and re-home Z before printing so Z homing uses the "
                    f"new z_offset (currently off by {nozzle_z:+.3f} mm).")
            level = LogLevel.WARNING if abs(nozzle_z) > 1e-3 else LogLevel.INFO
        elif homes_on_probe:
            tail = " — saved to calibration.ini, used for probing now; run Bed Mesh or restart LinuxCNC so Z homing picks it up."
            level = LogLevel.INFO
        else:
            tail = " — saved to calibration.ini, used for probing now."
            level = LogLevel.INFO
        console.log_event(
            f"{COMMAND}: z_offset: {z_offset:.3f}{at}{tail}",
            level=level, source="CMD",
        )
        if curve is not None:
            console.log_event(
                f"{COMMAND}: probe temperature curve: {curve}. The bed mesh takes the z_offset of the bed's "
                "temperature from now on.", level=LogLevel.INFO, source="CMD",
            )
        elif bed_temp is not None:
            console.log_event(
                f"{COMMAND}: for a temperature curve, run it again at other bed temperatures (e.g. 45 and 55 °C, "
                "the bed held there a few minutes so the probe warms up too).", level=LogLevel.DEBUG, source="CMD",
            )
        return z_offset

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def snapshot(self) -> dict[str, Any]:
        """The paper test for the Calibration tab: ``session`` (waiting for
        TESTZ / ACCEPT), ``moving``, and while a session is open the probe's
        trigger height, the nozzle's Z now, the z_offset ACCEPT would save
        and the probe offset the nozzle moved by."""
        session = self.session
        out: dict[str, Any] = {"session": session is not None, "moving": self.is_running()}
        if session is None:
            return out
        out.update(trigger_z=round(session.trigger_z, 4), x_offset=session.offsets.x, y_offset=session.offsets.y)
        try:
            stat = get_stat_channel()
            if stat is None:
                return out
            stat.poll()
            nozzle_z = self._checks._commanded_z(stat)
            out.update(nozzle_z=round(nozzle_z, 4), offset_now=round(session.z_offset(nozzle_z), 4))
        except Exception as exc:  # noqa: BLE001 - the card shows what it has
            logger.debug("ProbeCalibrateService.snapshot stat read failed: %s", exc)
        return out

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def abort(self) -> None:
        session = self.session
        self.session = None
        if session is not None and session.was_mesh_on:
            self._compensation_on()
        get_console_logger().log_event(f"{COMMAND} aborted: no z_offset taken.", level=LogLevel.INFO, source="CMD")

    # -- helpers ------------------------------------------------------- #

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def _require_session(self) -> Session:
        session = self.session
        if session is None:
            raise ProbeCalibrateError(f"no {COMMAND} is running.")
        return session

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    @staticmethod
    def _clear_work_z_offset(stat: Any, console: Any) -> None:
        """Clear any stale G54..G59.3 or G92 Z work offset: ``PROBE_CALIBRATE``
        and ``BED_MESH_CALIBRATE`` work in machine coordinates while prints run
        in G54, so a leftover Z touch-off silently shifts every print."""
        stat.poll()
        g5x = getattr(stat, "g5x_offset", None)
        if g5x is not None and len(g5x) > 2 and abs(float(g5x[2])) > 1e-4:
            old_g5x = float(g5x[2])
            try:
                mdi(stat, "G10 L2 P0 Z0")
            except ProbeError as exc:
                raise ProbeCalibrateError(str(exc)) from exc
            console.log_event(
                f"{COMMAND}: cleared Z work offset (G54..G59.3 was {old_g5x:+.3f} mm) so Z=0 matches the bed.",
                level=LogLevel.WARNING, source="CMD",
            )
        g92 = getattr(stat, "g92_offset", None)
        if g92 is not None and len(g92) > 2 and abs(float(g92[2])) > 1e-4:
            old_g92 = float(g92[2])
            try:
                mdi(stat, "G92.1")
            except ProbeError as exc:
                raise ProbeCalibrateError(str(exc)) from exc
            console.log_event(
                f"{COMMAND}: cleared G92 Z offset ({old_g92:+.3f} mm) so Z=0 matches the bed.",
                level=LogLevel.WARNING, source="CMD",
            )

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    @staticmethod
    def _reset_live_z_offset(console: Any) -> None:
        """Reset any tuned live Z offset (babystepping) to 0 so calibration
        starts clean and the old live offset is never left on top of the new
        probe z_offset."""
        from services.program.PrintTuningService import get_print_tuning_service

        tuning = get_print_tuning_service()
        old = float(tuning.z_offset)
        if abs(old) <= 1e-6:
            return
        tuning.set_z_offset(0.0)
        try:
            wait_eoffset(0.0)
        except ProbeError as exc:
            raise ProbeCalibrateError(str(exc)) from exc
        console.log_event(f"{COMMAND}: live Z offset ({old:+.3f} mm) reset to 0 for calibration.",
                          level=LogLevel.INFO, source="CMD")

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def _compensation_off(self, console: Any) -> bool:
        if not self._config.load_payload().get("bed_mesh"):
            return False
        from services.motion.BedMeshProbeService import BedMeshError, BedMeshProbeService
        from services.motion.BedMeshService import get_bed_mesh_service

        compensation = get_bed_mesh_service()
        if not compensation.is_enabled():
            return False
        compensation.set_enabled(False)
        try:
            BedMeshProbeService._wait_offset_zero()
        except BedMeshError as exc:
            compensation.set_enabled(True)
            raise ProbeCalibrateError(str(exc)) from exc
        console.log_event(f"{COMMAND}: bed mesh compensation switched off for the test.", level=LogLevel.DEBUG,
                          source="CMD")
        return True

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def _compensation_on(self) -> None:
        if not self._config.load_payload().get("bed_mesh"):
            return
        from services.motion.BedMeshService import get_bed_mesh_service

        get_bed_mesh_service().set_enabled(True)


_SERVICE: Optional[ProbeCalibrateService] = None


# @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
def get_probe_calibrate_service() -> ProbeCalibrateService:
    global _SERVICE
    if _SERVICE is None:
        _SERVICE = ProbeCalibrateService()
    return _SERVICE


__all__ = [
    "COMMAND", "MAX_TESTZ_MM", "ProbeCalibrateError", "ProbeCalibrateService", "Session",
    "get_probe_calibrate_service",
]
