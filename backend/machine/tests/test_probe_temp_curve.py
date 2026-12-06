"""The guided probe temperature curve: start -> probe -> heat -> probe ->
heat -> probe -> finished (``ProbeTempCurveService``)."""
from __future__ import annotations

import pytest
import services.calibration.CalibrationService as calibration
from exceptions import BadRequestError, ConflictError
from hardware.Connection import MachineState
from services.calibration.ProbeTempCurveService import (
    FINISHED,
    LIFT_MM,
    ProbeTempCurveService,
)


class Stat:
    def __init__(self):
        self.estop = False
        self.task_state = MachineState.ON.value
        self.position = [120.0, 110.0, 5.0]

    def poll(self):
        pass


class Calibrate:
    """The paper test: ``accept(z)`` as the card's ACCEPT does it."""

    def __init__(self, rig):
        self.rig = rig
        self.session = None
        self.accepted = 0

    def is_running(self):
        return False

    def snapshot(self):
        return {"session": self.session is not None, "moving": False}

    def start(self):
        self.session = object()

    def accept(self, z_offset):
        calibration.record_probe_z_offset(z_offset, self.rig.bed, record_curve=True)
        self.session = None
        self.accepted += 1

    def abort(self):
        self.session = None


@pytest.fixture
def rig():
    class Rig:
        bed = 22.0
        now = 0.0
        targets: list = []
        moves: list = []
        mdi: list = []

    r = Rig()
    r.targets, r.moves, r.mdi = [], [], []
    r.stat = Stat()
    r.calibrate = Calibrate(r)

    def run_mdi(line):
        r.mdi.append(line)
        r.calibrate.start()

    r.svc = ProbeTempCurveService(
        payload=dict, bed_temp=lambda: r.bed, set_bed=r.targets.append, stat=lambda: r.stat,
        move=lambda stat, line: r.moves.append(line), run_mdi=run_mdi, calibrate=r.calibrate,
        clock=lambda: r.now, threaded=False,
    )
    return r


def _heat_and_soak(rig, temp):
    rig.svc.tick()
    assert rig.svc.snapshot()["heating"]
    rig.bed = temp - 0.5
    rig.now += 60
    rig.svc.tick()  # at the target: the soak starts
    assert rig.svc.snapshot()["soak_left"] == 180
    rig.now += 179
    rig.svc.tick()
    assert rig.svc.step in (2, 4)
    rig.now += 1
    rig.svc.tick()


def test_the_whole_curve(rig):
    svc = rig.svc
    svc.start(45, 55, 3)
    assert svc.step == 1 and rig.targets == [0.0] and rig.mdi == ["PROBE_CALIBRATE"]
    assert svc.snapshot()["session"]  # the paper test's values on the card

    rig.calibrate.accept(1.000)  # point 1 cold
    svc.tick()
    assert rig.moves == ["G91", f"G0 Z{LIFT_MM:.1f}", "G90"]
    assert svc.step == 2 and rig.targets[-1] == 45
    _heat_and_soak(rig, 45)
    assert svc.step == 3 and len(rig.mdi) == 1  # waits for the operator's Probe

    svc.action({"probe": 1})
    assert rig.moves[-1] == "G53 G0 X120.0000 Y110.0000" and rig.mdi[-1] == "PROBE_CALIBRATE"
    rig.calibrate.accept(1.020)
    svc.tick()
    assert svc.step == 4 and rig.targets[-1] == 55
    _heat_and_soak(rig, 55)
    svc.action({"probe": 1})
    rig.calibrate.accept(1.035)
    svc.tick()

    assert svc.step == FINISHED and rig.targets[-1] == 0.0
    assert "parabola through 3 points" in svc.result
    assert calibration.calibration_file().state("probe_temp_curve")["result"] == svc.result
    assert len(svc.snapshot()["points"]) == 3


def test_start_clears_the_old_points_and_needs_a_cold_bed(rig):
    calibration.calibration_file().update({"CALIBRATION": {"PROBE_Z_OFFSET_TEMPS": "60.0:1.1000 70.0:1.2000"}})
    rig.bed = 40.0
    with pytest.raises(BadRequestError, match="cool below 35"):
        rig.svc.start(45, 55, 3)
    with pytest.raises(BadRequestError, match="above the first"):
        rig.svc.start(55, 45, 3)
    rig.bed = 25.0
    rig.svc.start(45, 55, 3)
    assert "PROBE_Z_OFFSET_TEMPS" not in calibration.calibration_file().values()
    with pytest.raises(ConflictError):
        rig.svc.start(45, 55, 3)


def test_skip_ends_the_soak(rig):
    rig.svc.start(45, 55, 10)
    rig.calibrate.accept(1.0)
    rig.svc.tick()
    with pytest.raises(BadRequestError, match="not soaking"):
        rig.svc.action({"skip": 1})
    rig.bed = 45.0
    rig.svc.tick()
    rig.svc.action({"skip": 1})
    rig.svc.tick()
    assert rig.svc.step == 3


def test_abort_and_estop_turn_the_bed_off(rig):
    rig.svc.start(45, 55, 3)
    rig.calibrate.accept(1.0)
    rig.svc.tick()
    assert rig.targets[-1] == 45
    rig.svc.action({"abort": 1})
    assert rig.svc.step == 0 and rig.targets[-1] == 0.0
    assert "aborted at step 2 (heat)" in rig.svc.result

    rig.bed = 22.0
    rig.svc.start(45, 55, 3)
    rig.stat.estop = True
    rig.svc.tick()
    assert rig.svc.step == 0 and rig.targets[-1] == 0.0 and rig.calibrate.session is None
    assert "E-stop" in rig.svc.result


def test_heating_times_out(rig):
    rig.svc.start(45, 55, 3)
    rig.calibrate.accept(1.0)
    rig.svc.tick()
    rig.now += 21 * 60
    rig.svc.tick()
    assert rig.svc.step == 0 and "did not reach 45" in rig.svc.result and rig.targets[-1] == 0.0


def test_catalog_item(monkeypatch, rig):
    import services.calibration.ProbeTempCurveService as curve_module
    import services.calibration.ShaperService as shaper
    import services.machine.HardwareConfigService as hw

    payload = {"probe": {"pin": "PB7"}, "tools": [{"id": "bed", "type": "heated_bed", "sensor": "th_bed",
                                                   "max_temp": 100}]}
    monkeypatch.setattr(hw.HardwareConfigService, "load_payload", lambda self: payload)
    monkeypatch.setattr(shaper.ShaperService, "available", lambda self: False)
    monkeypatch.setattr(curve_module, "get_probe_temp_curve_service", lambda: rig.svc)
    svc = calibration.CalibrationService()
    item = next(i for i in svc.listing()["items"] if i["id"] == "probe_temp_curve")
    assert item["available"] and not item["guided"] and item["values"]["steps"][0] == "start"
    assert [p["name"] for p in item["params"]] == ["temp1", "temp2", "soak"] and item["params"][1]["maximum"] == 95
    svc.start("probe_temp_curve", {"temp1": 45, "temp2": 55, "soak": 3})
    assert rig.svc.step == 1
    svc.submit("probe_temp_curve", {"abort": 1})
    assert rig.svc.step == 0
