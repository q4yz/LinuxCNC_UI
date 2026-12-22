"""The empty-bed check: pictures, refusing, "home anyway" (``BedCheckService``)
and where homing asks for it (``HomingRoutineService``)."""
from __future__ import annotations

import asyncio
import io
import threading

import numpy as np
import pytest
from PIL import Image

import services.vision.BedCheckService as module
from exceptions import BadRequestError, NotFoundError
from models.BedCheckModels import BedReferenceRequest
from services.vision.BedCheckService import BedCheckService
from tests.test_bed_compare import corners, picture
from tests.test_homing_routine import FakeConfig, machine  # noqa: F401 - a fixture


def _jpeg(image: np.ndarray) -> bytes:
    out = io.BytesIO()
    Image.fromarray((image * 255).astype("uint8")).save(out, "JPEG", quality=80)
    return out.getvalue()


@pytest.fixture
def camera(tmp_path, monkeypatch):
    """A service with a camera whose picture the test sets."""
    class Console:
        def log_event(self, *args, **kw):
            pass

    monkeypatch.setattr(module, "get_console_logger", lambda: Console())
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()

    class Camera:
        view: bytes | None = _jpeg(picture(0))
        settings = {"smart.bed_check": True}

        async def grab(self):
            return self.view

    cam = Camera()
    cam.service = BedCheckService(folder=tmp_path / "bed", grabber=cam.grab, settle_s=0,
                                  settings=lambda key, default: cam.settings.get(key, default))
    cam.service._loop = loop
    yield cam
    loop.call_soon_threadsafe(loop.stop)
    thread.join()
    loop.close()


def _mark(cam, z=0.0, hidden=None):
    cam.view = _jpeg(picture(z, seed=5))
    cam.service.take_picture()
    points = [{"x": x, "y": y} for x, y in corners(z)]
    cam.service.add_reference(BedReferenceRequest.model_validate({"corners": points, "hidden": hidden}))


def test_empty_passes_and_a_part_holds_with_the_picture(camera):
    _mark(camera, -200)
    _mark(camera, 0)
    camera.view = _jpeg(picture(-90))
    assert camera.service.refuse_z_homing() is None and camera.service.hold() is None

    camera.view = _jpeg(picture(-90, part=(80, 80, 30, 30, 20)))
    assert "something is on the bed" in (camera.service.refuse_z_homing() or "")
    hold, last = camera.service.hold(), camera.service.state().last
    assert hold is not None and last is not None and hold.picture == last.picture
    assert last.size_percent > 1 and len(last.patch) == 4
    assert camera.service.picture_path().read_bytes() == camera.view

    camera.view = _jpeg(picture(-90))  # cleared
    assert camera.service.refuse_z_homing() is None and camera.service.hold() is None


@pytest.mark.parametrize("view", [None, b"not a jpeg", _jpeg(picture(0) * 0.03)])
def test_it_refuses_when_it_cannot_tell(camera, view):
    _mark(camera)
    camera.view = view
    assert camera.service.refuse_z_homing()
    assert camera.service.state().last.clear is None


def test_it_refuses_without_a_picture_of_the_empty_bed(camera):
    assert "no picture of the empty bed" in camera.service.refuse_z_homing()


def test_home_anyway_counts_once_and_expires(camera, monkeypatch):
    camera.view = None
    assert camera.service.refuse_z_homing()
    camera.service.skip_next()
    assert camera.service.hold() is None and camera.service.state().skip_next
    assert camera.service.refuse_z_homing() is None
    assert camera.service.refuse_z_homing()
    camera.service.skip_next()
    now = module.time.monotonic()
    monkeypatch.setattr(module.time, "monotonic", lambda: now + module.SKIP_VALID_S + 1)
    assert camera.service.refuse_z_homing()


def test_references_are_kept_and_deleted(camera, tmp_path):
    with pytest.raises(BadRequestError):
        camera.service.add_reference(BedReferenceRequest.model_validate({"corners": [{"x": 0, "y": 0}] * 4}))
    _mark(camera)
    _mark(camera, -200)
    assert [r.id for r in BedCheckService(folder=tmp_path / "bed").state().references] == [1, 2]
    camera.service.delete_reference(1)
    assert not camera.service.reference_path(1).exists()
    assert [r.id for r in camera.service.state().references] == [2]
    with pytest.raises(NotFoundError):
        camera.service.delete_reference(1)


def test_off_unless_switched_on(tmp_path):
    assert BedCheckService(folder=tmp_path, settings=lambda key, default: default).enabled() is False


# -- homing ----------------------------------------------------------------- #


class _Guard:
    def __init__(self, calls, reason=None, on=True):
        self.calls, self.reason, self.on = calls, reason, on

    def enabled(self):
        return self.on

    def refuse_z_homing(self):
        self.calls.append(("look",))
        return self.reason


def _homing(machine, guard, gcode=None):  # noqa: F811
    service = machine.service({"gcode": gcode, "axes": "xyz"} if gcode else None)
    service._bed_check = guard
    return service


def _order(machine):  # noqa: F811
    return [c[-1] for c in machine.calls if c[0] in ("mdi", "home", "look")]


def _go(service, steps=None):
    from core.homing_routine import parse_homing_routine

    service.start(parse_homing_routine(steps) if steps else None)
    service.join(timeout=5)


def test_home_all_looks_between_xy_and_z(machine):  # noqa: F811
    _go(_homing(machine, _Guard(machine.calls)), "G28")
    assert _order(machine) == [0, 1, "look", 3]


def test_a_routine_looks_before_the_head_goes_over_the_bed(machine):  # noqa: F811
    _go(_homing(machine, _Guard(machine.calls), "G91\nG0 Z5\nG90\nG28 X\nG28 Y\nG53 G0 X100 Y100\nG28 Z"))
    assert _order(machine) == ["G91", "G0 Z5", "G90", 0, 1, "look", "G53 G0 X100 Y100", 3]


@pytest.mark.parametrize("steps", ["G28 Z", "G28 Z\nG28 X Y"])
def test_z_alone_or_first_homes_xy_before_it(machine, steps):  # noqa: F811
    _go(_homing(machine, _Guard(machine.calls)), steps)
    assert _order(machine)[:4] == [1, 0, "look", 3]


def test_something_on_the_bed_stops_before_z(machine):  # noqa: F811
    _go(_homing(machine, _Guard(machine.calls, "bed check: a part")), "G28")
    assert _order(machine) == [0, 1, "look"]
    assert machine.stat.homed == [1, 1, 1, 0]
    assert "bed check: a part" in machine.events[-1][1]


def test_xy_alone_and_a_switched_off_check_do_not_look(machine):  # noqa: F811
    _go(_homing(machine, _Guard(machine.calls)), "G28 X Y")
    _go(_homing(machine, _Guard(machine.calls, on=False)), "G28")
    assert ("look",) not in machine.calls


def test_a_plain_machine_homes_through_the_service_only_with_the_check(machine):  # noqa: F811
    on, off = (_homing(machine, _Guard(machine.calls, on=state)) for state in (True, False))
    assert on.handles("all") and on.handles("z") and not on.handles("x")
    assert not off.handles("all")


@pytest.mark.parametrize("gcode, expected", [
    ("G91\nG0 Z5\nG90\nG28 X\nG28 Y\nG53 G0 X100 Y100\nG28 Z", ["G91", "G0 Z5", "G90", 0, 1]),
    ("G28", [0, 1]), (None, [0, 1]), ("G28 Z\nG28 X Y", [0, 1]),
])
def test_home_xy_only_stops_before_the_bed(machine, gcode, expected):  # noqa: F811
    service = _homing(machine, _Guard(machine.calls), gcode)
    service.start_xy()
    service.join(timeout=5)
    assert _order(machine) == expected
