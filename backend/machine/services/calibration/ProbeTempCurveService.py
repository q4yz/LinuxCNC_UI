"""The probe temperature curve, guided from the Calibration tab:

    start -> probe -> heat -> probe -> heat -> probe -> finished

* **start** (bed cold, Z homed): the saved curve points are removed (a new
  curve), the bed is switched off and the first paper test starts at the
  position the nozzle is at (``PROBE_CALIBRATE``).
* **probe**: the paper test (``TESTZ`` / ``ACCEPT`` from the card).
  ``ACCEPT`` saves the point ``(bed °C, z_offset)`` as always
  (:func:`record_probe_z_offset`); the nozzle then lifts
  :data:`LIFT_MM`.
* **heat**: the bed to the next temperature, held there ``soak`` minutes
  so the probe warms up as it will in a print (*Skip* ends the wait).
  Then *Probe*: back to the start X / Y, the next paper test.
* **finished**: the bed off, the curve's description as the result.

*Abort* (or E-stop / machine off / a lost bed sensor) ends it with the bed
off; the points taken so far stay.
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any

from exceptions import BadRequestError, ConflictError
from hardware.Connection import stoppable_sequence

logger = logging.getLogger("backend.services.calibration.ProbeTempCurveService")

CALIBRATION_ID = "probe_temp_curve"
STEPS = ["start", "probe", "heat", "probe", "heat", "probe", "finished"]
PROBE_STEPS = (1, 3, 5)
HEAT_STEPS = (2, 4)
FINISHED = 6
#: The nozzle lifts this much after each ACCEPT (clear of the bed and the
#: probe's trigger for the next probing).
LIFT_MM = 10.0
#: The bed counts as at its target within this (°C).
AT_TARGET_C = 1.0
#: The first point must be this far (°C) below the first heated one.
COLD_MARGIN_C = 10.0
#: The bed must reach its target within this (s).
HEAT_TIMEOUT_S = 20 * 60.0
TICK_S = 1.0


class ProbeTempCurveService:
    def __init__(
        self,
        *,
        payload: Callable[[], Mapping[str, Any]] | None = None,
        bed_temp: Callable[[], float | None] | None = None,
        set_bed: Callable[[float], None] | None = None,
        stat: Callable[[], Any] | None = None,
        move: Callable[[Any, str], None] | None = None,
        run_mdi: Callable[[str], None] | None = None,
        calibrate: Any | None = None,
        clock: Callable[[], float] = time.monotonic,
        threaded: bool = True,
    ) -> None:
        self._payload = payload or _load_payload
        self._bed_temp = bed_temp or (lambda: _bed_temperature(self._payload()))
        self._set_bed = set_bed or (lambda t: _set_bed(self._payload(), t))
        self._stat = stat or _stat
        self._move = move or _move
        self._run_mdi = run_mdi or _run_mdi
        self._calibrate = calibrate
        self._clock = clock
        self._threaded = threaded
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._reset()
        self.result: str | None = None

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def _reset(self) -> None:
        self.step = 0
        self.temps: list[float] = []
        self.soak_s = 0.0
        self.target: float | None = None
        self.heat_since: float | None = None
        self.soak_since: float | None = None
        self.start_xy: tuple[float, float] | None = None
        self.accepted_at_step = 0
        self.pending_probe = False

    # -- state --------------------------------------------------------- #

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    @property
    def calibrate(self) -> Any:
        if self._calibrate is None:
            from services.calibration.ProbeCalibrateService import (
                get_probe_calibrate_service,
            )

            self._calibrate = get_probe_calibrate_service()
        return self._calibrate

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def is_active(self) -> bool:
        return 0 < self.step < FINISHED

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def snapshot(self) -> dict[str, Any]:
        """For the card: the step, the bed, the soak time left, the points
        and the curve, and — in a probe step — the paper test's values."""
        from core.calibration_file import PROBE_Z_OFFSET_TEMPS
        from core.probe_temperature import OffsetCurve, parse_points
        from services.calibration.CalibrationService import calibration_file

        points = parse_points(calibration_file().values().get(PROBE_Z_OFFSET_TEMPS))
        curve = OffsetCurve.fit(points)
        out: dict[str, Any] = {
            "step": self.step, "steps": STEPS, "active": self.is_active(),
            "temps": list(self.temps), "target": self.target, "bed_temp": _round(self._safe_bed_temp()),
            "heating": self.step in HEAT_STEPS and self.soak_since is None,
            "soak_left": self._soak_left(), "points": [[t, z] for t, z in points],
            "curve": curve.describe() if curve is not None else None,
        }
        if self.step in PROBE_STEPS:
            out.update(self.calibrate.snapshot())
            out["probing"] = self.pending_probe
        return out

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def _soak_left(self) -> float | None:
        if self.step not in HEAT_STEPS or self.soak_since is None:
            return None
        return round(max(0.0, self.soak_s - (self._clock() - self.soak_since)), 0)

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def _safe_bed_temp(self) -> float | None:
        try:
            return self._bed_temp()
        except Exception as exc:  # noqa: BLE001 - the card shows "—"
            logger.debug("bed temperature unavailable: %s", exc)
            return None

    # -- the operator's actions ---------------------------------------- #

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def start(self, temp1: float, temp2: float, soak_min: float) -> str:
        with self._lock:
            if self.is_active():
                raise ConflictError("The probe temperature curve is already running.")
            if not temp1 < temp2:
                raise BadRequestError("The second temperature must be above the first.")
            bed = self._safe_bed_temp()
            if bed is None:
                raise BadRequestError("The bed's temperature cannot be read (no heated bed or LinuxCNC not running).")
            if bed > temp1 - COLD_MARGIN_C:
                raise BadRequestError(f"The bed is at {bed:.0f} °C: let it cool below {temp1 - COLD_MARGIN_C:.0f} °C "
                                      "first, the first point is the cold one.")
            stat = self._stat()
            if stat is None:
                raise BadRequestError("LinuxCNC is not running.")
            stat.poll()
            position = list(getattr(stat, "position", []) or [])
            if len(position) < 2:
                raise BadRequestError("The machine's position cannot be read.")
            from core.calibration_file import PROBE_Z_OFFSET_TEMPS, VALUES
            from services.calibration.CalibrationService import calibration_file

            self._set_bed(0.0)
            self.run_probe_command()  # raises (not homed, E-stop …) before anything is changed
            calibration_file().update({VALUES: {PROBE_Z_OFFSET_TEMPS: None}})
            self._reset()
            self.temps = [float(temp1), float(temp2)]
            self.soak_s = max(0.0, float(soak_min)) * 60.0
            self.start_xy = (float(position[0]), float(position[1]))
            self.step = 1
            self.accepted_at_step = self.calibrate.accepted
            self.result = None
        self._console(f"Probe temperature curve: point 1 of 3 at the cold bed ({bed:.0f} °C) — paper test.")
        self._spawn()
        return "Probe temperature curve started: the paper test at the cold bed."

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def action(self, values: Mapping[str, float]) -> str:
        """The card's buttons: ``probe`` (the next paper test), ``skip``
        (end the soak), ``abort``."""
        if values.get("abort"):
            return self.abort("aborted")
        with self._lock:
            if values.get("skip"):
                if self.step not in HEAT_STEPS or self.soak_since is None:
                    raise BadRequestError("Nothing to skip: the bed is not soaking.")
                self.soak_s = 0.0
                return "Soak skipped."
            if values.get("probe"):
                if self.step not in PROBE_STEPS:
                    raise BadRequestError("Not at a probe step.")
                if self.calibrate.session is not None or self.calibrate.is_running() or self.pending_probe:
                    raise ConflictError("The paper test is already running.")
                self.pending_probe = True
            else:
                raise BadRequestError("probe=1, skip=1 or abort=1.")
        if not self._threaded:
            self.tick()
        return "Probing…"

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def abort(self, why: str = "aborted") -> str:
        with self._lock:
            was = self.step
            if self.calibrate.session is not None:
                self.calibrate.abort()
            self._bed_off()
            self._reset()
        if was and was < FINISHED:
            self.result = f"{why} at step {was} ({STEPS[was]}); the bed is off"
            self._record(self.result)
            self._console(f"Probe temperature curve {self.result}.", error=why != "aborted")
        return f"Probe temperature curve {why}."

    # -- the steps ------------------------------------------------------ #

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def tick(self) -> None:
        """One look at the machine (every :data:`TICK_S` on the thread)."""
        with self._lock:
            if not self.is_active():
                return
            stat = self._stat()
            if stat is not None:
                stat.poll()
                if stat.estop or not _machine_on(stat):
                    self._fail("stopped: E-stop / machine off")
                    return
            if self.step in PROBE_STEPS:
                self._tick_probe(stat)
            else:
                self._tick_heat()

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def _tick_probe(self, stat: Any) -> None:
        calibrate = self.calibrate
        if calibrate.accepted > self.accepted_at_step:
            self.accepted_at_step = calibrate.accepted
            try:
                self._move(stat, "G91")
                self._move(stat, f"G0 Z{LIFT_MM:.1f}")
                self._move(stat, "G90")
            except Exception as exc:  # noqa: BLE001
                self._fail(f"the lift after ACCEPT failed: {exc}")
                return
            if self.step == PROBE_STEPS[-1]:
                self._finish()
                return
            self.step += 1
            self.target = self.temps[(self.step - 2) // 2]
            self.heat_since, self.soak_since = self._clock(), None
            self._set_bed(self.target)
            self._console(f"Probe temperature curve: heating the bed to {self.target:.0f} °C.")
            return
        if self.pending_probe and calibrate.session is None and not calibrate.is_running():
            self.pending_probe = False
            try:
                if self.start_xy is not None:
                    self._move(stat, f"G53 G0 X{self.start_xy[0]:.4f} Y{self.start_xy[1]:.4f}")
                self.run_probe_command()
            except Exception as exc:  # noqa: BLE001 - the operator may press Probe again
                detail = getattr(exc, "detail", None) or exc
                self._console(f"Probe temperature curve: the paper test did not start: {detail}", error=True)

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def _tick_heat(self) -> None:
        temp = self._safe_bed_temp()
        if temp is None:
            self._fail("the bed's temperature cannot be read")
            return
        now = self._clock()
        assert self.target is not None
        if self.soak_since is None:
            if temp >= self.target - AT_TARGET_C:
                self.soak_since = now
                self._console(f"Probe temperature curve: bed at {temp:.0f} °C, holding it "
                              f"{self.soak_s / 60:.0f} min so the probe warms up.")
            elif self.heat_since is not None and now - self.heat_since > HEAT_TIMEOUT_S:
                self._fail(f"the bed did not reach {self.target:.0f} °C in {HEAT_TIMEOUT_S / 60:.0f} min")
            return
        if now - self.soak_since >= self.soak_s:
            self.step += 1
            point = (self.step + 1) // 2
            self._console(f"Probe temperature curve: point {point} of 3 at {temp:.0f} °C — press Probe on the card "
                          "for the paper test.")

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def _finish(self) -> None:
        from core.calibration_file import PROBE_Z_OFFSET_TEMPS
        from core.probe_temperature import OffsetCurve, parse_points
        from services.calibration.CalibrationService import calibration_file

        self._bed_off()
        points = parse_points(calibration_file().values().get(PROBE_Z_OFFSET_TEMPS))
        curve = OffsetCurve.fit(points)
        self._reset()
        self.step = FINISHED
        self.result = curve.describe() if curve is not None else f"{len(points)} points — no curve (too close together)"
        self._record(self.result)
        self._console(f"Probe temperature curve finished: {self.result}. The bed is off.")

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def _fail(self, why: str) -> None:
        self.abort(why)

    # -- helpers ------------------------------------------------------- #

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def run_probe_command(self) -> None:
        self._run_mdi("PROBE_CALIBRATE")

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def _bed_off(self) -> None:
        try:
            self._set_bed(0.0)
        except Exception as exc:  # noqa: BLE001
            logger.warning("probe temperature curve: bed off failed: %s", exc)

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    @staticmethod
    def _record(result: str) -> None:
        from services.calibration.CalibrationService import record

        record(CALIBRATION_ID, result)

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    @staticmethod
    def _console(text: str, error: bool = False) -> None:
        from services.machine.ConsoleLogger import LogLevel, get_console_logger

        get_console_logger().log_event(text, level=LogLevel.ERROR if error else LogLevel.INFO, source="CMD")

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    def _spawn(self) -> None:
        if not self._threaded or (self._thread is not None and self._thread.is_alive()):
            return
        self._thread = threading.Thread(target=self._loop, name="probe-temp-curve", daemon=True)
        self._thread.start()

    # @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
    @stoppable_sequence()
    def _loop(self) -> None:
        while self.is_active():
            try:
                self.tick()
            except Exception as exc:
                logger.exception("probe temperature curve crashed")
                self._fail(f"crashed: {exc}")
            time.sleep(TICK_S)


# @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
def _round(value: float | None) -> float | None:
    return round(value, 1) if value is not None else None


# @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
def _machine_on(stat: Any) -> bool:
    from hardware.Connection import MachineState

    return stat.task_state == MachineState.ON.value


# @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
def _load_payload() -> Mapping[str, Any]:
    from services.machine.HardwareConfigService import HardwareConfigService

    return HardwareConfigService().load_payload()


# @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
def bed_heater(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    """The profile's heated bed (with a sensor), or ``None``."""
    for tool in payload.get("tools") or []:
        if isinstance(tool, dict) and tool.get("type") == "heated_bed" and tool.get("sensor"):
            return tool
    return None


# @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
def _bed_temperature(payload: Mapping[str, Any]) -> float | None:
    from services.motion.Probing import bed_temperature

    return bed_temperature(payload)


# @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
def _set_bed(payload: Mapping[str, Any], target: float) -> None:
    from dtos.tools.HeaterDto import HeaterSettingsDTO
    from services.temperature.HeaterService import get_heater_service

    bed = bed_heater(payload)
    if bed is None:
        raise BadRequestError("The profile has no heated bed.")
    get_heater_service().set_heater(HeaterSettingsDTO(id=str(bed["id"]), target_temperature=float(target),
                                                      enable=target > 0))


# @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
def _stat() -> Any:
    from hardware import get_stat_channel

    return get_stat_channel()


# @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
def _move(stat: Any, line: str) -> None:
    from services.motion.Probing import mdi

    mdi(stat, line)


# @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
def _run_mdi(line: str) -> None:
    from services.machine.StateService import get_state_service

    get_state_service().run_mdi(line)


_SERVICE: ProbeTempCurveService | None = None


# @intent:INT-0053 The probe's z_offset is found by a paper test and kept per bed temperature
def get_probe_temp_curve_service() -> ProbeTempCurveService:
    global _SERVICE
    if _SERVICE is None:
        _SERVICE = ProbeTempCurveService()
    return _SERVICE


__all__ = ["CALIBRATION_ID", "STEPS", "ProbeTempCurveService", "bed_heater", "get_probe_temp_curve_service"]
