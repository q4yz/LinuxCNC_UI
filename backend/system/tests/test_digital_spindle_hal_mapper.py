"""DigitalSpindleHalMapper — `.agent/component/digital_spindle.md` § 3.

Transport-independent: every test here builds a plain spindle dict
(the shape `hardware_json_generator._tool_payload_from_spindle_digital`
emits) and never mentions an MCU connection type — that split is the
whole point of the component/router boundary.
"""

from __future__ import annotations

from models.machineconfig.HalFragmentModels import PinRole
from services.halcompiler.components.DigitalSpindleHalMapper import DigitalSpindleHalMapper
from models.machineconfig.HardwareJsonModels import Tool
from tests.hal_wires import mapped, wires


def _spindle_fragment(spindle):
    return mapped(DigitalSpindleHalMapper.to_fragment, Tool.model_validate({"type": "spindle_digital", **spindle}))


FULL_SPINDLE = {
    "id": "spindle_digital",
    "type": "spindle_digital",
    "min_rpm": 5000.0,
    "max_rpm": 24000.0,
    "spindle_number": 0,
    "rpm_scale": 1.0,
    "run_pin": "vfd0:run-forward",
    "reverse_pin": "vfd0:run-reverse",
    "speed_pin": "vfd0:rpm-in",
    "speed_fb_pin": "vfd0:rpm-out",
    "at_speed_pin": "vfd0:at-speed",
    "fault_pin": "vfd0:fault",
    "is_connected_pin": "vfd0:is-connected",
    "error_count_pin": "vfd0:error-count",
}


def _signals(fragment):
    return {r.signal for r in fragment.requests}


def test_unscaled_speed_command_binds_directly_no_scale_block():
    fragment = _spindle_fragment(FULL_SPINDLE)
    assert "net spindle-speed-cmd spindle.0.speed-out" in wires(fragment)
    assert not any("scale-spindle_digital-cmd" in line for line in fragment.loadrt)

    request = next(r for r in fragment.requests if r.role is PinRole.SPINDLE_OUT and r.pin.pin_id == "rpm-in")
    assert request.signal == "spindle_digital-target-rpm"


def test_scaled_speed_command_gets_its_own_scale_block_and_signal():
    spindle = dict(FULL_SPINDLE, rpm_scale=2.5)
    fragment = _spindle_fragment(spindle)

    assert "net spindle-speed-cmd spindle.0.speed-out => scale-spindle_digital-cmd.in" in wires(fragment)
    assert "loadrt scale names=scale-spindle_digital-cmd" in fragment.loadrt
    assert "setp scale-spindle_digital-cmd.gain 2.5" in fragment.setp
    assert "net spindle_digital-speed-out scale-spindle_digital-cmd.out" in wires(fragment)

    request = next(r for r in fragment.requests if r.pin.pin_id == "rpm-in")
    assert request.signal == "spindle_digital-target-rpm"


def test_speed_command_always_gets_a_mux2_selector_between_gcode_and_web_override():
    fragment = _spindle_fragment(FULL_SPINDLE)
    assert "loadrt mux2 names=mux2-spindle_digital" in fragment.loadrt
    assert any(a.func == "mux2-spindle_digital" for a in fragment.addf)
    assert "net spindle-speed-cmd => mux2-spindle_digital.in0" in wires(fragment)
    assert "net spindle_digital-web-target-rpm => mux2-spindle_digital.in1" in wires(fragment)
    assert "net spindle_digital-use-web-rpm => mux2-spindle_digital.sel" in wires(fragment)
    assert "net spindle_digital-target-rpm mux2-spindle_digital.out" in wires(fragment)


def test_scaled_speed_command_feeds_the_scaled_signal_into_mux2_in0():
    spindle = dict(FULL_SPINDLE, rpm_scale=2.5)
    fragment = _spindle_fragment(spindle)
    assert "net spindle_digital-speed-out => mux2-spindle_digital.in0" in wires(fragment)


def test_run_pin_always_requested_reverse_pin_only_when_declared():
    fragment = _spindle_fragment(FULL_SPINDLE)
    assert "net spindle-forward spindle.0.forward" in wires(fragment)
    assert "net spindle-reverse spindle.0.reverse" in wires(fragment)
    assert {"spindle-forward", "spindle-reverse"} <= _signals(fragment)

    no_reverse = dict(FULL_SPINDLE)
    del no_reverse["reverse_pin"]
    fragment = _spindle_fragment(no_reverse)
    assert not any("reverse" in n for n in wires(fragment))
    assert "spindle-reverse" not in _signals(fragment)


def test_at_speed_pin_present_wires_the_drives_own_bit():
    fragment = _spindle_fragment(FULL_SPINDLE)
    assert "net spindle-at-speed => spindle.0.at-speed" in wires(fragment)
    assert not any(line.startswith("loadrt near") for line in fragment.loadrt)


def test_speed_fb_only_derives_at_speed_with_a_near_component():
    spindle = dict(FULL_SPINDLE, min_rpm=5000.0)
    del spindle["at_speed_pin"]
    fragment = _spindle_fragment(spindle)

    assert "loadrt near names=near-spindle_digital-at-speed" in fragment.loadrt
    assert "setp near-spindle_digital-at-speed.scale 1.02" in fragment.setp
    assert "setp near-spindle_digital-at-speed.difference 250.0" in fragment.setp
    assert "net spindle_digital-target-rpm => near-spindle_digital-at-speed.in1" in wires(fragment)
    assert "net spindle-speed-fb => near-spindle_digital-at-speed.in2" in wires(fragment)
    assert "net spindle-at-speed near-spindle_digital-at-speed.out => spindle.0.at-speed" in wires(fragment)


def test_no_feedback_at_all_forces_at_speed_true():
    spindle = {"id": "spindle_digital", "run_pin": "vfd0:run-forward", "speed_pin": "vfd0:rpm-in"}
    fragment = _spindle_fragment(spindle)
    assert "setp spindle.0.at-speed true" in fragment.setp
    assert not any("at-speed" in n for n in wires(fragment))
    assert not any(line.startswith("loadrt near") for line in fragment.loadrt)


def test_health_pins_get_requests_but_no_component_side_net():
    fragment = _spindle_fragment(FULL_SPINDLE)
    signals = _signals(fragment)
    assert {"spindle_digital-fault", "spindle_digital-is-connected", "spindle_digital-error-count"} <= signals
    for signal in ("spindle_digital-fault", "spindle_digital-is-connected", "spindle_digital-error-count"):
        assert not any(signal in n for n in wires(fragment))


def test_health_pins_are_independently_optional():
    spindle = dict(FULL_SPINDLE)
    del spindle["fault_pin"]
    fragment = _spindle_fragment(spindle)
    signals = _signals(fragment)
    assert "spindle_digital-fault" not in signals
    assert {"spindle_digital-is-connected", "spindle_digital-error-count"} <= signals


def test_spindle_number_selects_the_linuxcnc_spindle_index():
    spindle = dict(FULL_SPINDLE, id="spindle_digital_test", spindle_number=1)
    fragment = _spindle_fragment(spindle)
    assert "net spindle-forward spindle.1.forward" in wires(fragment)
    assert "net spindle-speed-cmd spindle.1.speed-out" in wires(fragment)


def test_mux2_instance_is_named_per_spindle_to_avoid_multi_spindle_collisions():
    spindle = dict(FULL_SPINDLE, id="spindle_digital_test", spindle_number=1)
    fragment = _spindle_fragment(spindle)
    assert "loadrt mux2 names=mux2-spindle_digital_test" in fragment.loadrt
    assert "net spindle_digital_test-target-rpm mux2-spindle_digital_test.out" in wires(fragment)


def test_missing_spindle_number_defaults_to_zero():
    spindle = {"id": "spindle_digital", "run_pin": "vfd0:run-forward", "speed_pin": "vfd0:rpm-in"}
    fragment = _spindle_fragment(spindle)
    assert "net spindle-forward spindle.0.forward" in wires(fragment)
