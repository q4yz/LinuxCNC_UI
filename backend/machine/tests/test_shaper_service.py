"""Input shaper / skew at runtime and the resonance test signal (ShaperService)."""
from __future__ import annotations

import pytest

import services.calibration.ShaperService as module
from dtos.calibration.CalibrationPinsDto import ShaperPins
from exceptions import BadRequestError


class Pin:
    def __init__(self):
        self.value = None

    def set_value(self, value):
        self.value = value


@pytest.fixture
def service(monkeypatch):
    s = module.ShaperService()
    s._pins = ShaperPins(*(Pin() for _ in range(7)))
    payload = {"input_shaper": {"freq_x": 50.0, "freq_y": 40.0}, "skew_correction": {"xy_factor": 0.001},
               "axes": [{"id": "x", "joint_numbers": [0]}, {"id": "y", "joint_numbers": [1]},
                        {"id": "z", "joint_numbers": [2]}]}
    monkeypatch.setattr(module.ShaperService, "_payload", staticmethod(lambda: payload))

    class Console:
        def log_event(self, *a, **k):
            pass

    import services.machine.ConsoleLogger as console_module
    monkeypatch.setattr(console_module, "get_console_logger", lambda: Console())
    return s


def test_starts_at_the_profile(service, monkeypatch):
    pins = service._pins
    monkeypatch.setattr(module.ShaperMapper, "create_ShaperPins", staticmethod(lambda: pins))
    service.preload_hal_pins()
    service.apply_initial()
    assert service._pins.shaper_freq_x.value == 50.0 and service._pins.shaper_freq_y.value == 40.0
    assert service._pins.skew_xy.value == 0.001 and service._pins.resonance_amp_x.value == 0.0


def test_set_input_shaper(service):
    assert service.run_command("SET_INPUT_SHAPER SHAPER_FREQ_X=61.2")
    assert service._pins.shaper_freq_x.value == 61.2 and service.freq["y"] == 0.0
    with pytest.raises(BadRequestError):
        service.run_command("SET_INPUT_SHAPER SHAPER_FREQ_Y=900")


def test_set_skew(service):
    assert service.run_command("SET_SKEW XY=142.0,140.8,100")
    assert service._pins.skew_xy.value == pytest.approx(0.0084867, rel=1e-3)
    assert service.run_command("SET_SKEW CLEAR=1") and service._pins.skew_xy.value == 0.0
    for bad in ("SET_SKEW XY=1,2", "SET_SKEW XY=100,100,200", "SET_SKEW"):
        with pytest.raises(BadRequestError):
            service.run_command(bad)
    assert service.run_command("G0 X1") is False


def test_needs_the_sections(service, monkeypatch):
    monkeypatch.setattr(module.ShaperService, "_payload", staticmethod(lambda: {}))
    with pytest.raises(BadRequestError):
        service.run_command("SET_INPUT_SHAPER SHAPER_FREQ_X=50")


def test_test_signal(service):
    service.test_signal("y", 0.05, 40.0)
    assert service._pins.resonance_amp_y.value == 0.05 and service._pins.resonance_amp_x.value == 0.0
    assert service._pins.resonance_freq.value == 40.0
    service.stop_test()
    assert service._pins.resonance_amp_y.value == 0.0


def test_available_on_corexy_too(monkeypatch):
    """CoreXY shapes X / Y before the belt mixing (CoreXyHalMapper)."""
    from services.calibration.ShaperService import ShaperService

    svc = ShaperService()
    monkeypatch.setattr(ShaperService, "_payload", staticmethod(lambda: {"kinematics": "corexy", "skew_correction": {}}))
    assert svc.available()
    monkeypatch.setattr(ShaperService, "_payload", staticmethod(lambda: {"kinematics": "corexy"}))
    assert not svc.available()


def test_align_delay_is_the_largest_shaper_delay(service):
    """Z / the extruder (align-j<n>) and the shapers pad to the largest
    shaper's own delay, so every joint runs equally far behind the planner."""
    pins = {"shape-j0.own-delay": 0.00565, "shape-j1.own-delay": 0.0046}
    assert service.sync_align_delay(pins.get) == pytest.approx(0.00565)
    assert service._pins.align_delay.value == pytest.approx(0.00565)
    pins["shape-j0.own-delay"] = 0.0  # X shaper switched off
    assert service.sync_align_delay(pins.get) == pytest.approx(0.0046)
    assert service.sync_align_delay(lambda pin: None) is None  # no jointshape loaded
