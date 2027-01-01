"""Spaghetti detection: when it looks, warns, pauses and gives up
(``SpaghettiService``), and the detector's own process (``detector_worker``)
with a detector made for the test."""
from __future__ import annotations

import asyncio
import io
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import services.vision.SpaghettiService as module
from exceptions import ServiceUnavailableError
from services.vision.DetectorProcess import DetectorProcess
from services.vision.SpaghettiService import SpaghettiService
from services.vision.detectors import DEFAULT_DETECTOR, DETECTORS, DetectorError, FailureDetector
from services.vision.detectors.printguard_light import PrintGuardLight, squares


def jpeg(level: int = 128, size: tuple[int, int] = (320, 240)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (level, level, level)).save(out, "JPEG")
    return out.getvalue()


class Fake(FailureDetector):
    id = "fake"
    name = "Fake"
    license = "MIT"
    source = "https://example.com"
    thresholds = {"low": 0.9, "normal": 0.7, "high": 0.5}
    ready = True

    def installed(self) -> bool:
        return self.ready

    def install(self) -> None: ...
    def load(self) -> None: ...
    def score(self, jpeg: bytes) -> float: return 0.0


class Rig:
    """The service with a clock, a job, a camera and scores the test sets."""

    def __init__(self, tmp_path, monkeypatch) -> None:
        self.now = 1000.0
        self.moving = True
        self.job: object | None = type("Job", (), {"file": "part.ngc"})()
        self.scores: list[float | str] = []
        self.looks = self.pauses = self.stops = self.installs = 0
        self.said: list[str] = []
        self.settings = {"smart.spaghetti": True, "smart.spaghetti_detector": "fake"}
        rig = self

        class Process:
            def __init__(self, detector_id, folder):
                self.detector_id = detector_id

            async def look(self, frame):
                rig.looks += 1
                score = rig.scores.pop(0) if rig.scores else 0.0
                if isinstance(score, str):
                    raise DetectorError(score)
                return score

            async def install(self):
                rig.installs += 1
                raise DetectorError("no network")

            async def stop(self):
                rig.stops += 1

        async def grab():
            return jpeg()

        def pause():
            rig.pauses += 1
            rig.moving = False

        monkeypatch.setitem(DETECTORS, "fake", Fake)
        monkeypatch.setattr(module, "DetectorProcess", Process)
        monkeypatch.setattr(module, "get_job_tracker", lambda: type("T", (), {"current": lambda _: rig.job})())
        monkeypatch.setattr(module, "get_console_logger", lambda: type(
            "C", (), {"log_event": lambda _, text, **kw: rig.said.append(text)})())
        self.service = SpaghettiService(tmp_path, grab, lambda key, default: self.settings.get(key, default),
                                        lambda: self.moving, pause, lambda: self.now)

    async def run(self, seconds: int) -> None:
        for _ in range(seconds):
            self.now += 1
            await self.service.tick()


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setattr(Fake, "ready", True)
    return Rig(tmp_path, monkeypatch)


@pytest.mark.asyncio
async def test_three_bad_pictures_in_a_row_warn_once(rig):
    rig.scores = [0.9, 0.9, 0.1, 0.9, 0.9, 0.1]
    await rig.run(48)
    assert rig.looks == 6 and rig.service.hold() is None
    rig.scores = [0.9, 0.9, 0.95]
    await rig.run(24)
    hold = rig.service.hold()
    assert hold is not None and hold.score == 0.95 and not hold.paused and hold.file == "part.ngc"
    assert rig.pauses == 0 and rig.service.picture_path().read_bytes() == jpeg()
    looks = rig.looks
    await rig.run(60)  # nobody answers: no more looking, no more messages
    assert rig.looks == looks and len(rig.said) == 1

    rig.service.dismiss()
    await rig.run(100)
    assert rig.looks == looks  # the grace time
    await rig.run(40)
    assert rig.looks > looks and rig.service.hold() is None


@pytest.mark.asyncio
async def test_it_pauses_when_set_and_watches_again_after_resume(rig):
    rig.settings["smart.spaghetti_action"] = "pause"
    rig.scores = [0.9] * 3
    await rig.run(30)
    assert rig.pauses == 1 and rig.service.hold().paused
    looks = rig.looks
    await rig.run(300)
    assert rig.looks == looks and rig.service.hold() is not None  # paused: the notice stays

    rig.moving = True  # resumed elsewhere
    rig.scores = [0.9] * 3
    await rig.run(100)
    assert rig.service.hold() is None and rig.pauses == 1
    await rig.run(60)
    assert rig.pauses == 2

    rig.moving, rig.scores = True, [0.9] * 50
    rig.service.dismiss(ignore_print=True)
    await rig.run(400)
    assert rig.pauses == 2 and rig.service.state().ignored
    rig.job = type("Job", (), {"file": "next.ngc"})()  # the next print is watched
    await rig.run(30)
    assert rig.pauses == 3


@pytest.mark.asyncio
async def test_a_print_stopped_during_the_look_is_not_paused(rig):
    rig.settings["smart.spaghetti_action"] = "pause"
    rig.scores = [0.9] * 3
    await rig.run(10)
    look = rig.service._score_now

    async def slow(detector):
        found = await look(detector)
        rig.moving = False
        return found

    rig.service._score_now = slow
    await rig.run(10)
    assert rig.pauses == 0 and rig.service.hold() is None


@pytest.mark.asyncio
async def test_blind_never_stops_a_print_and_says_so_once(rig):
    rig.settings["smart.spaghetti_action"] = "pause"
    rig.scores = ["the picture is too dark"] * 100
    await rig.run(200)
    assert rig.pauses == 0 and rig.service.hold() is None and len(rig.said) == 1
    assert (rig.service.state().status, rig.service.state().reason) == ("error", "the picture is too dark")
    rig.scores = []
    await rig.run(10)
    assert rig.service.state().status == "watching"


@pytest.mark.asyncio
async def test_off_and_between_prints_nothing_runs(rig):
    await rig.run(10)
    rig.job = None
    await rig.run(2)
    assert rig.stops == 1 and rig.service.state().status == "ready"
    looks = rig.looks
    rig.job, rig.settings["smart.spaghetti"] = object(), False
    await rig.run(30)
    assert rig.looks == looks and rig.service.state().status == "off"


@pytest.mark.asyncio
async def test_it_downloads_only_when_on_and_without_a_print(rig, monkeypatch):
    monkeypatch.setattr(Fake, "ready", False)
    rig.settings["smart.spaghetti"] = False
    rig.job = None
    await rig.run(5)
    rig.settings["smart.spaghetti"], rig.job = True, object()
    await rig.run(5)
    assert rig.installs == 0 and "print has ended" in rig.service.state().reason
    rig.job = None
    for _ in range(3):
        await rig.run(1)
        await asyncio.sleep(0)
    assert rig.installs == 1 and rig.service.state().reason == "no network"
    await rig.run(590)
    await asyncio.sleep(0)
    assert rig.installs == 1
    await rig.run(15)
    await asyncio.sleep(0)
    assert rig.installs == 2
    with pytest.raises(ServiceUnavailableError):
        await rig.service.test()


def test_every_detector_keeps_the_interface(tmp_path):
    assert DEFAULT_DETECTOR in DETECTORS
    for key, cls in DETECTORS.items():
        detector = cls(tmp_path / key)
        assert cls.id == key and cls.name and cls.license and cls.source.startswith("https://")
        assert set(cls.thresholds) == {"low", "normal", "high"}
        assert 1 >= cls.thresholds["low"] > cls.thresholds["normal"] > cls.thresholds["high"] > 0
        assert detector.installed() is False and not (tmp_path / key).exists()


def test_the_settings_page_offers_every_detector():
    page = Path(__file__).resolve().parents[3] / "frontend/src/settings/definitions/smart.ts"
    for key in DETECTORS:
        assert f'value: "{key}"' in page.read_text(encoding="utf-8")


# -- the process ------------------------------------------------------------- #

_PLUGIN = '''
import os, sys
from services.vision import detectors
from services.vision.detectors.base import FailureDetector

class Child(FailureDetector):
    id = "child"; name = license = source = "x"; thresholds = {}
    def installed(self): return True
    def install(self): self.folder.mkdir(parents=True); (self.folder / "there").write_text("x")
    def load(self):
        print("a library that prints")
        if self.folder.name == "broken": raise RuntimeError("no model")
    def score(self, jpeg):
        if self.folder.name == "crash": os.kill(os.getpid(), 4)
        return len(jpeg) / 10000
detectors.DETECTORS["child"] = Child
'''


@pytest.fixture
def child(tmp_path, monkeypatch):
    """A detector the worker process knows through a ``sitecustomize``."""
    import sys

    plugin = tmp_path / "plugin"
    plugin.mkdir()
    (plugin / "childdetector.py").write_text(_PLUGIN)
    (plugin / "sitecustomize.py").write_text("import childdetector\n")
    monkeypatch.setattr(sys, "path", [str(plugin), *sys.path])
    return lambda name: DetectorProcess("child", tmp_path / name)


@pytest.mark.asyncio
async def test_the_process_installs_scores_and_goes_on_after_a_bad_picture(child, tmp_path):
    process = child("fine")
    await process.install()
    assert (tmp_path / "fine" / "there").exists()
    good = jpeg()
    assert await process.look(good) == pytest.approx(min(1, len(good) / 10000), abs=1e-4)
    with pytest.raises(DetectorError, match="too dark"):
        await process.look(jpeg(3))
    with pytest.raises(DetectorError):
        await process.look(b"no picture")
    pid = process._process.pid
    await process.look(good)
    assert process._process.pid == pid
    await process.stop()


@pytest.mark.asyncio
async def test_a_process_that_crashes_or_cannot_load_says_why(child):
    crash = child("crash")
    with pytest.raises(DetectorError, match="signal 4"):
        await crash.look(jpeg())
    with pytest.raises(DetectorError, match="no model"):
        await child("broken").look(jpeg())


# -- PrintGuard Light --------------------------------------------------------- #

@pytest.mark.parametrize("size, count", [((640, 640), 1), ((640, 480), 2), ((1280, 720), 2), ((720, 1280), 2),
                                         ((4000, 200), 4)])
def test_squares_reach_both_ends(size, count):
    found = squares(*size)
    side = min(size)
    assert len(found) == count
    assert all(b[2] - b[0] == b[3] - b[1] == side for b in found)
    if count > 1:
        assert found[0][:2] == (0, 0) and found[-1][2:] == size


def test_the_pictures_are_prepared_as_the_model_wants_them():
    tensors = PrintGuardLight._tensors(jpeg(255, (1280, 720)))
    assert len(tensors) == 2 and tensors[0].shape == (1, 3, 256, 256) and tensors[0].dtype == np.float32
    assert tensors[0][0, :, 0, 0] == pytest.approx([2.249, 2.429, 2.640], abs=0.01)


def test_a_damaged_download_is_not_kept(tmp_path, monkeypatch):
    import httpx

    monkeypatch.setattr(httpx, "get", lambda url, **kw: httpx.Response(200, content=b"x",
                                                                       request=httpx.Request("GET", url)))
    with pytest.raises(DetectorError, match="checksum"):
        PrintGuardLight(tmp_path / "d").install()
    assert not list((tmp_path / "d").iterdir())
