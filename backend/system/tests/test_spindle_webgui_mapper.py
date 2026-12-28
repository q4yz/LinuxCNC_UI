"""SpindleWebguiMapper — `webgui_connections.hal` bindings for one spindle.

Pin names verified against the real runtime consumer,
`common/mappers/tools/SpindleDigitalMapper.py::from_dict_to_SpindleDigitalPins`
— `suffix = tool_id.replace("spindle_digital", "")`, `TargetRpm`
capitalised exactly that way, everything else lower-hyphenated.
"""

from __future__ import annotations

from services.halcompiler.components.SpindleWebguiMapper import SpindleWebguiMapper
from models.machineconfig.HardwareJsonModels import Tool
from tests.hal_wires import connected, wires


def _spindle_lines(spindle):
    return connected(SpindleWebguiMapper.connect, Tool.model_validate({"type": "spindle_digital", **spindle}))


FULL_SPINDLE = {
    "id": "spindle_digital",
    "run_pin": "vfd0:run-forward",
    "reverse_pin": "vfd0:run-reverse",
    "speed_pin": "vfd0:rpm-in",
    "speed_fb_pin": "vfd0:rpm-out",
    "at_speed_pin": "vfd0:at-speed",
    "fault_pin": "vfd0:fault",
    "is_connected_pin": "vfd0:is-connected",
    "error_count_pin": "vfd0:error-count",
}


def test_commanded_speed_is_always_bound():
    lines = _spindle_lines({"id": "spindle_digital", "run_pin": "vfd0:run-forward"})
    assert "net spindle_digital-target-rpm => webgui.TargetRpm" in wires(lines)


def test_absolute_override_pins_are_always_wired_onto_the_mux2_signals():
    lines = _spindle_lines({"id": "spindle_digital", "run_pin": "vfd0:run-forward"})
    assert "net spindle_digital-web-target-rpm webgui.absolute-master-override => mux2-spindle_digital.in1" in wires(lines)
    assert "net spindle_digital-use-web-rpm webgui.absolute-master-override-enable => mux2-spindle_digital.sel" in wires(lines)


def test_absolute_override_pins_get_a_suffixed_pin_for_a_second_spindle():
    lines = _spindle_lines(
        {"id": "spindle_digital_test", "run_pin": "vfd0:run-forward"}
    )
    assert "net spindle_digital_test-web-target-rpm webgui.absolute-master-override_test => mux2-spindle_digital_test.in1" in wires(lines)
    assert "net spindle_digital_test-use-web-rpm webgui.absolute-master-override-enable_test => mux2-spindle_digital_test.sel" in wires(lines)


def test_full_spindle_binds_every_readout():
    lines = _spindle_lines(FULL_SPINDLE)
    assert "net spindle-speed-fb => webgui.rpm-out" in wires(lines)
    assert "net spindle-at-speed => webgui.spindle-at-speed" in wires(lines)
    assert "net spindle-forward => webgui.spindle-forward" in wires(lines)
    assert "net spindle-reverse => webgui.spindle-reverse" in wires(lines)
    assert "net spindle_digital-is-connected => webgui.is-connected" in wires(lines)
    assert "net spindle_digital-error-count => webgui.error-count" in wires(lines)
    # The runtime's "last error" is this compiler's "fault" signal.
    assert "net spindle_digital-fault => webgui.last-error" in wires(lines)


def test_second_spindle_gets_a_suffixed_pin_never_colliding_with_the_first():
    lines = _spindle_lines(dict(FULL_SPINDLE, id="spindle_digital_test"))
    assert "net spindle_digital_test-target-rpm => webgui.TargetRpm_test" in wires(lines)
    assert "net spindle-at-speed => webgui.spindle-at-speed_test" in wires(lines)
    assert "net spindle_digital_test-is-connected => webgui.is-connected_test" in wires(lines)
    # No bare (unsuffixed) pin name leaked through.
    assert not any(line.endswith("webgui.TargetRpm") for line in lines)


def test_at_speed_only_bound_when_the_signal_actually_exists():
    """No `at_speed_pin` and no `speed_fb_pin` -> `DigitalSpindleHalMapper`
    forces `at-speed` true via `setp`, no `spindle-at-speed` signal at
    all — binding it here would reference a signal nothing wrote."""
    minimal = {"id": "spindle_digital", "run_pin": "vfd0:run-forward"}
    lines = _spindle_lines(minimal)
    assert not any("spindle-at-speed" in line for line in lines)


def test_optional_pins_are_independently_optional():
    minimal = {"id": "spindle_digital", "run_pin": "vfd0:run-forward"}
    lines = _spindle_lines(minimal)
    assert not any("reverse" in line for line in lines)
    assert not any("is-connected" in line for line in lines)
    assert not any("error-count" in line for line in lines)
    assert not any("last-error" in line for line in lines)
    assert not any("rpm-out" in line for line in lines)
