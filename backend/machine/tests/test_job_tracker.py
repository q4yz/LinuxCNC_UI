"""A print is one job in the telemetry: Running from Start, its homing and
levelling included, until the program has ended (JobTracker)."""
from __future__ import annotations

from types import SimpleNamespace

from services.program.JobTracker import JobTracker

ON, IDLE, READING = 4, 1, 2


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _stat(interp=IDLE, estop=0, task_state=ON):
    return SimpleNamespace(interp_state=interp, estop=estop, task_state=task_state)


def test_a_job_spans_homing_gaps_and_the_program():
    clock = Clock()
    job = JobTracker(clock)
    assert job.view(_stat(), False) == (False, None)
    job.start("/nc/benchy.ngc")
    assert job.view(_stat(), True) == (True, "/nc/benchy.ngc")          # homing (print start worker)
    clock.t = 5.0
    assert job.view(_stat(), False) == (True, "/nc/benchy.ngc")         # a gap between steps
    clock.t = 5.5
    assert job.view(_stat(READING), False) == (True, "/nc/benchy.ngc")  # the program
    clock.t = 100.0
    assert job.view(_stat(), False) == (True, "/nc/benchy.ngc")         # ended: settling
    clock.t = 101.0
    assert job.view(_stat(), False) == (True, "/nc/benchy.ngc")
    clock.t = 102.5
    assert job.view(_stat(), False) == (False, None)                    # idle 2 s: over
    assert job.view(_stat(READING), False) == (False, None)             # an MDI line later is no job


def test_stop_and_estop_end_it_at_once():
    job = JobTracker(Clock())
    job.start("/nc/a.ngc")
    job.stop()
    assert job.view(_stat(READING), False) == (False, None)
    job.start("/nc/a.ngc")
    assert job.view(_stat(READING, estop=1), False) == (False, None)


def test_telemetry_reports_the_job_and_its_file(monkeypatch):
    import services.program.JobTracker as tracker_mod
    import services.program.PrintStartService as start_mod
    from services.machine.ServoThreadService import ServoThreadService

    job = JobTracker(Clock())
    monkeypatch.setattr(tracker_mod, "_tracker", job)

    class Starter:
        def is_running(self):
            return True

    monkeypatch.setattr(start_mod, "get_print_start_service", lambda: Starter())
    stat = SimpleNamespace(task_state=ON, estop=0, task_mode=1, interp_state=IDLE, file="/nc/other.ngc")
    job.start("/nc/benchy.ngc")
    dto = ServoThreadService._snapshot(stat, [])
    assert dto.job_active is True and dto.file == "/nc/benchy.ngc"
    job.stop()
    dto = ServoThreadService._snapshot(stat, [])
    assert dto.job_active is False and dto.file == "/nc/other.ngc"


def test_a_velocity_extrusion_file_needs_the_hal_for_it(tmp_path, monkeypatch):
    """Converted for velocity extrusion, on a HAL / extruder component without
    it nothing would extrude: Start refuses then."""
    import pytest

    import hardware.Connection as connection
    import services.machine.HardwareConfigService as hw_mod
    from core.velocity_extrusion import VE_MARKER
    from services.program.ProgramService import ProgramService

    class Config:
        def load_payload(self):
            return {"tools": [{"id": "heater_extruder", "type": "extruder"}]}

    monkeypatch.setattr(hw_mod, "HardwareConfigService", Config)
    ve_file = tmp_path / "benchy.ngc"
    ve_file.write_text(f"{VE_MARKER}\nG1 X1\nM2\n")
    plain = tmp_path / "plain.ngc"
    plain.write_text("G1 X1 A1\nM2\n")

    monkeypatch.setattr(connection, "read_hal_pin", lambda pin: None)  # an old component: no ve-ratio
    with pytest.raises(RuntimeError, match="velocity extrusion"):
        ProgramService._require_velocity_extrusion(str(ve_file))
    ProgramService._require_velocity_extrusion(str(plain))  # an A file runs anywhere

    monkeypatch.setattr(connection, "read_hal_pin", lambda pin: 0.0 if pin == "extruder-heater_extruder.ve-ratio" else None)
    ProgramService._require_velocity_extrusion(str(ve_file))
