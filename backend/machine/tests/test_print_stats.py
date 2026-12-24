"""The print statistics (JobTracker results, JobHistory) and the timelapse
recorder (TimelapseService)."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from services.camera.TimelapseService import FramePoint, TimelapseService, cut_jpeg, layer_lines, slicer_frames
from services.program.JobHistory import JobHistory
from services.program.JobTracker import JobTracker

ON, OFF, IDLE, READING = 4, 3, 1, 2


class Clock:
    def __init__(self, t: float = 0.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def _stat(interp=IDLE, line=0, estop=0, task_state=ON, vel=0.0):
    return SimpleNamespace(interp_state=interp, motion_line=line, estop=estop, task_state=task_state,
                           current_vel=vel)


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
    assert items[0]["mode"] == "layer" and items[0]["saved"] is False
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


async def _jpeg():
    return b"\xff\xd8frame\xff\xd9"


def test_slicer_frames_are_found_and_merged(tmp_path):
    path = tmp_path / "p.ngc"
    path.write_text("G1 X1\nG1 X2\nG4 P1  ; [timelapse frame] TIMELAPSE_TAKE_FRAME\n"
                    "G4 P1  ; [timelapse frame] M240\n;LAYER_CHANGE\nG1 X3\n"
                    "; M971 S11 C10 O0  ; [not a LinuxCNC M-code]\nG1 X4\n")
    assert slicer_frames(str(path)) == [FramePoint(3, 2), FramePoint(7, 6)]


def test_a_slicer_frame_is_taken_while_the_head_stands_at_it(tmp_path, monkeypatch):
    import services.program.JobTracker as tracker_mod

    tracker, _, _, _ = _tracker()
    monkeypatch.setattr(tracker_mod, "_tracker", tracker)
    program = tmp_path / "part.ngc"
    program.write_text("\n".join(["G1 X0"] * 9 + ["G0 X100 Y100", "G4 P1  ; [timelapse frame] M240"]
                                  + ["G1 X1"] * 20) + "\n")
    clock = Clock(0.0)
    grabs = []

    async def grab():
        grabs.append(clock.t)
        return await _jpeg()

    service = TimelapseService(tmp_path / "tl", grabber=grab, enabled=lambda: True, clock=clock)

    async def run():
        tracker.start("part.ngc", str(program))
        tracker.view(_stat(READING, 10, vel=80.0), False)   # parking move to line 10
        await service.tick()
        assert grabs == []
        tracker.view(_stat(READING, 10, vel=0.0), False)    # arrived, the dwell
        await service.tick()
        assert grabs == []                                   # standing, not long enough yet
        clock.t += 0.2
        await service.tick()
        assert len(grabs) == 1                               # the frame
        tracker.view(_stat(READING, 25, vel=50.0), False)
        await service.tick()
        assert len(grabs) == 1                               # one frame per slicer frame

    monkeypatch.setattr("shutil.which", lambda name: None)
    asyncio.run(run())
    assert service._rec is not None and service._rec.mode == "slicer"


def test_no_layers_a_frame_every_30_s(tmp_path, monkeypatch):
    import services.program.JobTracker as tracker_mod

    tracker, _, _, _ = _tracker()
    monkeypatch.setattr(tracker_mod, "_tracker", tracker)
    clock = Clock(0.0)
    grabs = []

    async def grab():
        grabs.append(clock.t)
        return await _jpeg()

    service = TimelapseService(tmp_path / "tl", grabber=grab, enabled=lambda: True, clock=clock)

    async def run():
        tracker.start("part.ngc", _program(tmp_path))
        for t in (0, 10, 29, 30, 45, 61):
            clock.t = t
            await service.tick()

    asyncio.run(run())
    assert grabs == [0, 30, 61]


def test_the_last_three_are_kept_and_saved_ones_stay(tmp_path, monkeypatch):
    import services.program.JobTracker as tracker_mod

    tracker, _, wall, _ = _tracker()
    monkeypatch.setattr(tracker_mod, "_tracker", tracker)
    monkeypatch.setattr("shutil.which", lambda name: None)
    service = TimelapseService(tmp_path / "tl", grabber=_jpeg, enabled=lambda: True)
    program = _program(tmp_path)

    async def one_print(name: str) -> str:
        wall.t += 3600
        tracker.start(name, program)
        await service.tick()
        tracker.stop()
        await service.tick()
        return next(m["id"] for m in service.list() if m["file"] == name)

    async def run():
        first = await one_print("p1.ngc")
        assert service.save(first)
        for n in range(2, 6):
            await one_print(f"p{n}.ngc")

    asyncio.run(run())
    items = service.list()
    recent = [m["file"] for m in items if not m["saved"]]
    assert recent == ["p5.ngc", "p4.ngc", "p3.ngc"]          # newest first; p2 dropped
    assert [m["file"] for m in items if m["saved"]] == ["p1.ngc"]
    assert not service.save("nope")


def test_grab_frame_falls_back_to_detected_camera_when_no_default(monkeypatch):
    from routers import camera as camera_router
    from services.camera import TimelapseService as tl_mod
    from services.camera import camera_detection
    from services.camera.SharedMjpegProxy import MjpegFanout

    monkeypatch.setattr(camera_router._supervisor, "read_default_device_id", lambda: None)
    monkeypatch.setattr(camera_router._supervisor, "read_ip_camera_url", lambda: "http://cam.local/stream")
    monkeypatch.setattr(
        camera_detection, "detect_usb_cameras",
        lambda: [SimpleNamespace(id="/dev/video0", name="USB Cam", index=0)],
    )
    tried = []
    released = []

    async def fake_chunks():
        yield b"--boundary\r\nContent-Type: image/jpeg\r\n\r\n\xff\xd8hello\xff\xd9\r\n"

    async def fake_subscribe(camera_id):
        tried.append(camera_id)
        if camera_id == "/dev/video0":
            raise RuntimeError("usb busy")
        return "multipart/x-mixed-replace", fake_chunks(), object(), camera_id

    monkeypatch.setattr(tl_mod, "_last_camera_id", None)
    monkeypatch.setattr(camera_router, "_subscribe_camera", fake_subscribe)
    monkeypatch.setattr(MjpegFanout, "release", classmethod(lambda cls, url, sub: released.append(url)))

    frame = asyncio.run(tl_mod.grab_frame(timeout=1.0))
    assert tried == ["/dev/video0", "http://cam.local/stream"]
    assert frame == b"\xff\xd8hello\xff\xd9"
    assert released == ["http://cam.local/stream"]
    assert tl_mod._last_camera_id == "http://cam.local/stream"


def test_video_filter_applies_mirror_and_rotation():
    from services.camera.TimelapseService import video_filter

    even = "scale=trunc(iw/2)*2:trunc(ih/2)*2"
    assert video_filter(0, False) == even
    assert video_filter(90, False) == f"transpose=1,{even}"
    assert video_filter(180, False) == f"hflip,vflip,{even}"
    assert video_filter(270, False) == f"transpose=2,{even}"
    assert video_filter(0, True) == f"hflip,{even}"
    assert video_filter(180, True) == f"hflip,hflip,vflip,{even}"


def test_the_recording_cameras_orientation_counts(monkeypatch):
    """Not another camera's: neither one that merely has a setting, nor the
    default when its stream did not open."""
    from services.camera import TimelapseService as tl_mod

    monkeypatch.setattr("core.ui_settings_reader.read_ui_setting", lambda key, default=None: {"cam2": {"rotate": 180}})
    monkeypatch.setattr(tl_mod, "_candidate_camera_ids", lambda: ["cam1", "cam2"])
    monkeypatch.setattr(tl_mod, "_last_camera_id", None)
    assert tl_mod.camera_orientation() == (0, False)
    monkeypatch.setattr(tl_mod, "_last_camera_id", "cam2")  # cam1 failed: grab_frame fell back
    assert tl_mod.camera_orientation() == (180, False)


def test_an_orientation_changed_during_the_print_is_used(tmp_path, monkeypatch):
    import services.program.JobTracker as tracker_mod

    tracker, _, wall, _ = _tracker()
    monkeypatch.setattr(tracker_mod, "_tracker", tracker)
    monkeypatch.setattr("shutil.which", lambda name: None)
    now = [(0, False)]
    service = TimelapseService(tmp_path / "tl", grabber=_jpeg, enabled=lambda: True, orientation=lambda: now[0])
    program = _program(tmp_path)

    async def run():
        wall.t += 60
        tracker.start("part.ngc", program)
        await service.tick()
        now[0] = (90, True)
        tracker.stop()
        await service.tick()

    asyncio.run(run())
    item = service.list()[0]
    assert (item["rotate"], item["mirror"]) == (90, True)


def test_camera_orientation_reads_camera_preferences(monkeypatch):
    from services.camera import TimelapseService as tl_mod

    monkeypatch.setattr(tl_mod, "_last_camera_id", None)

    prefs = {
        "/dev/video0": {"rotate": 180, "mirror": True, "customName": "Nozzle"},
        "/dev/video2": {"rotate": 90, "mirror": False},
    }
    monkeypatch.setattr("core.ui_settings_reader.read_ui_setting", lambda key, default=None: prefs if key == "camera.preferences" else default)
    monkeypatch.setattr("routers.camera._supervisor.read_default_device_id", lambda: "/dev/video0")
    assert tl_mod.camera_orientation() == (180, True)
    assert tl_mod.camera_orientation("/dev/video2") == (90, False)
    assert tl_mod.camera_orientation("/dev/video9") == (0, False)


def test_timelapse_records_orientation_in_meta_and_passes_filter_to_ffmpeg(tmp_path, monkeypatch):
    import services.program.JobTracker as tracker_mod
    from services.camera import TimelapseService as tl_mod

    tracker, _, wall, _ = _tracker()
    monkeypatch.setattr(tracker_mod, "_tracker", tracker)
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/ffmpeg" if name == "ffmpeg" else None)

    ffmpeg_calls: list[tuple[str, ...]] = []

    class FakeProc:
        returncode = 0

        async def communicate(self):
            return b"", b""

    async def fake_exec(*args, **kwargs):
        ffmpeg_calls.append(args)
        Path(args[-1]).write_bytes(b"mp4")
        return FakeProc()

    monkeypatch.setattr(tl_mod.asyncio, "create_subprocess_exec", fake_exec)
    service = TimelapseService(
        tmp_path / "tl",
        grabber=_jpeg,
        enabled=lambda: True,
        orientation=lambda: (180, True),
    )
    program = _program(tmp_path)

    async def run():
        wall.t += 60
        tracker.start("part.ngc", program)
        await service.tick()
        tracker.stop()
        await service.tick()

    asyncio.run(run())
    items = service.list()
    assert len(items) == 1
    assert items[0]["rotate"] == 180
    assert items[0]["mirror"] is True
    assert len(ffmpeg_calls) == 1
    vf_idx = ffmpeg_calls[0].index("-vf")
    assert ffmpeg_calls[0][vf_idx + 1] == tl_mod.video_filter(180, True)

