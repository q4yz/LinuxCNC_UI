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
