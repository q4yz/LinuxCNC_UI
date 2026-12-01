"""The print statistics (JobTracker results, JobHistory) and the timelapse
recorder (TimelapseService)."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from services.camera.TimelapseService import TimelapseService, cut_jpeg, layer_lines
from services.program.JobHistory import JobHistory
from services.program.JobTracker import JobTracker

ON, OFF, IDLE, READING = 4, 3, 1, 2


class Clock:
    def __init__(self, t: float = 0.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def _stat(interp=IDLE, line=0, estop=0, task_state=ON):
    return SimpleNamespace(interp_state=interp, motion_line=line, estop=estop, task_state=task_state)


def _program(tmp_path, lines=100, filament=None, layers=()):
    body = [f"G1 X{i} Y0" for i in range(lines)]
    for n in layers:
        body[n - 1] = ";LAYER_CHANGE"
    if filament is not None:
        body[0] = f"; LINUXCNC_UI_FILAMENT_MM: {filament}"
    path = tmp_path / "part.ngc"
    path.write_text("\n".join(body) + "\n")
    return str(path)


def _tracker():
    clock, wall = Clock(), Clock(1000.0)
    tracker = JobTracker(clock, wall)
    events = []
    tracker.add_listener(lambda event, job, result: events.append((event, job.file, result)))
    return tracker, clock, wall, events


# -- how a job ended ------------------------------------------------------- #

def test_a_job_that_reached_its_end_completed(tmp_path):
    tracker, clock, _, events = _tracker()
    tracker.start("part.ngc", _program(tmp_path))
    tracker.view(_stat(READING, 50), False)
    tracker.view(_stat(READING, 99), False)
    clock.t = 10.0
    tracker.view(_stat(IDLE, 99), False)
    clock.t = 13.0
    assert tracker.view(_stat(IDLE, 99), False) == (False, None)
    assert events == [("start", "part.ngc", None), ("end", "part.ngc", "completed")]


@pytest.mark.parametrize("how, result", [
    ("stop", "cancelled"), ("estop", "aborted"), ("off", "aborted"), ("idle", "failed"),
])
def test_a_job_that_ended_early(tmp_path, how, result):
    tracker, clock, _, events = _tracker()
    tracker.start("part.ngc", _program(tmp_path))
    tracker.view(_stat(READING, 40), False)
    if how == "stop":
        tracker.stop()
    elif how == "estop":
        tracker.view(_stat(READING, 40, estop=1), False)
    elif how == "off":
        tracker.view(_stat(IDLE, 40, task_state=OFF), False)
    else:
        clock.t = 10.0
        tracker.view(_stat(IDLE, 40), False)
        clock.t = 13.0
        tracker.view(_stat(IDLE, 40), False)
    assert events[-1] == ("end", "part.ngc", result)
    assert tracker.current() is None


def test_power_off_after_the_end_still_completed(tmp_path):
    """Power on for the job switches the machine off once it ended."""
    tracker, _, _, events = _tracker()
    tracker.start("part.ngc", _program(tmp_path))
    tracker.view(_stat(READING, 100), False)
    tracker.view(_stat(IDLE, 100, task_state=OFF), False)
    assert events[-1][2] == "completed"


# -- the history ----------------------------------------------------------- #

def test_the_history_records_jobs_and_sums_them(tmp_path):
    tracker, clock, wall, _ = _tracker()
    history = JobHistory(tmp_path / "jobs.db", clock=wall)
    tracker.add_listener(history.on_job)
    path = _program(tmp_path, filament=2000.0)

    tracker.start("part.ngc", path)       # completes after 1 h
    tracker.view(_stat(READING, 100), False)
    wall.t += 3600
    tracker.stop()

    wall.t += 60
    tracker.start("part.ngc", path)       # stopped halfway after 30 min
    tracker.view(_stat(READING, 50), False)
    wall.t += 1800
    tracker.stop()

    jobs = history.jobs()
    assert [j["result"] for j in jobs] == ["cancelled", "completed"]   # newest first
    assert jobs[0]["filament_mm"] == pytest.approx(1000.0)            # half the file
    totals = history.totals()
    assert totals["jobs"] == 2
    assert totals["print_time_s"] == pytest.approx(5400)
    assert totals["filament_mm"] == pytest.approx(3000.0)
    assert totals["by_result"] == {"completed": 1, "cancelled": 1, "aborted": 0, "failed": 0}
    assert history.delete(jobs[0]["id"]) and history.totals()["jobs"] == 1
    assert history.clear() == 1


def test_a_mistaken_start_is_not_a_print(tmp_path):
    tracker, _, wall, _ = _tracker()
    history = JobHistory(tmp_path / "jobs.db", clock=wall)
    tracker.add_listener(history.on_job)
    tracker.start("part.ngc", _program(tmp_path))
    tracker.stop()
    assert history.jobs() == []


# -- the timelapse --------------------------------------------------------- #

def test_layer_lines_and_jpeg_cutting(tmp_path):
    path = tmp_path / "p.ngc"
    path.write_text("G1 X1\n;LAYER_CHANGE\nG1 X2\n; CHANGE_LAYER\n;LAYER:3\n; layer note\n")
    assert layer_lines(str(path)) == [2, 4, 5]
    assert cut_jpeg(b"--b\r\n\xff\xd8abc\xff\xd9--b") == b"\xff\xd8abc\xff\xd9"
    assert cut_jpeg(b"\xff\xd8abc") is None


def test_a_frame_per_layer_then_the_list(tmp_path, monkeypatch):
    import services.program.JobTracker as tracker_mod

    tracker, _, _, _ = _tracker()
    monkeypatch.setattr(tracker_mod, "_tracker", tracker)
    grabs = []

    async def grab():
        grabs.append(1)
        return b"\xff\xd8frame\xff\xd9"

    service = TimelapseService(tmp_path / "tl", grabber=grab, enabled=lambda: True)

    async def run():
        tracker.start("part.ngc", _program(tmp_path, layers=(10, 20, 30)))
        await service.tick()                          # recording, before layer 1
        assert grabs == []
        tracker.view(_stat(READING, 25), False)       # layers 1 and 2 passed: one frame
        await service.tick()
        tracker.view(_stat(READING, 31), False)
        await service.tick()
        tracker.stop()
        await service.tick()                          # the end: a last frame

    monkeypatch.setattr("shutil.which", lambda name: None)  # no ffmpeg here
    asyncio.run(run())
    items = service.list()
    assert len(items) == 1 and items[0]["frames"] == 3 and items[0]["layers"] == 3
    assert items[0]["recording"] is False and items[0]["video"] is False
    tid = items[0]["id"]
    assert service.frame(tid, 1) is not None and service.frame(tid, 4) is None
    assert service.frame("../etc", 1) is None
    assert service.delete(tid) and service.list() == []


def test_off_or_no_camera_records_nothing(tmp_path, monkeypatch):
    import services.program.JobTracker as tracker_mod

    tracker, _, _, _ = _tracker()
    monkeypatch.setattr(tracker_mod, "_tracker", tracker)

    async def no_camera():
        return None

    off = TimelapseService(tmp_path / "off", grabber=no_camera, enabled=lambda: False)
    cam = TimelapseService(tmp_path / "cam", grabber=no_camera, enabled=lambda: True)

    async def run():
        tracker.start("part.ngc", _program(tmp_path, layers=(10,)))
        for service in (off, cam):
            await service.tick()
        tracker.view(_stat(READING, 50), False)
        tracker.stop()
        for service in (off, cam):
            await service.tick()
            await service.tick()

    asyncio.run(run())
    assert off.list() == [] and cam.list() == []
    meta_files = list((tmp_path / "cam").glob("*/meta.json"))
    assert meta_files == []  # the empty recording was removed
