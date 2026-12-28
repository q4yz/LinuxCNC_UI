"""FanHalMapper — `.agent/component/fan.md` § 3.

Two `kind`s, two entirely different control models:

* `"part"` — a plain direct pin route, operator/G-code commandable
  (the write side, `webgui.<id> => <id>-SP`, lives in
  `webgui_connections.hal` via `FanWebguiMapper`).
* `"heater"` — a `wcomp` (window comparator) + `conv_bit_float` +
  `scale` chain gates the fan on the referenced heater's own sensor
  reading; never commandable by webgui at all.
"""

from __future__ import annotations

from models.machineconfig.HalFragmentModels import PinRole
from services.halcompiler.components.FanHalMapper import FanHalMapper
from models.machineconfig.HardwareJsonModels import Fan, TemperatureSensor, Tool
from tests.hal_wires import mapped, wires


def _fan_fragment(fan, heaters_by_id, sensors_by_id):
    """The mapper takes typed records; the fixtures stay readable dicts."""
    return mapped(
        FanHalMapper.to_fragment,
        Fan.model_validate({"pin": "", **fan}),
        {k: Tool.model_validate({"type": "extruder", **v}) for k, v in heaters_by_id.items()},
        {k: TemperatureSensor.model_validate(v) for k, v in sensors_by_id.items()},
    )


_HEATER = {"id": "heater_extruder", "sensor": "extruder"}
_SENSOR = {"id": "extruder", "pin": "PF4"}


def test_part_fan_gets_exactly_one_pin_request_and_no_other_hal():
    fan = {"id": "fan", "pin": "PA8", "kind": "part"}
    fragment = _fan_fragment(fan, {}, {})

    assert fragment.loadrt == []
    assert fragment.addf == []
    assert fragment.setp == []
    assert wires(fragment) == []
    [request] = fragment.requests
    assert request.signal == "fan-SP"
    assert request.role is PinRole.ANALOG_OUT
    assert request.pin.pin_id == "PA8"
    assert request.owner == "fan"


def test_kind_defaults_to_part_when_absent():
    fan = {"id": "fan", "pin": "PA8"}
    fragment = _fan_fragment(fan, {}, {})
    assert len(fragment.requests) == 1
    assert wires(fragment) == []


def test_no_pin_means_an_entirely_empty_fragment():
    fan = {"id": "fan", "kind": "part"}
    fragment = _fan_fragment(fan, {}, {})
    assert fragment.requests == []
    assert wires(fragment) == []


def test_heater_fan_wires_the_wcomp_conv_scale_chain():
    fan = {
        "id": "heater_fan_heatbreak_cooling_fan",
        "pin": "PA9",
        "kind": "heater",
        "heater": "heater_extruder",
        "heater_temp": 60,
        "fan_speed": 0.8,
    }
    fragment = _fan_fragment(
        fan, {"heater_extruder": _HEATER}, {"extruder": _SENSOR}
    )

    assert "loadrt wcomp names=wcomp-heater_fan_heatbreak_cooling_fan" in fragment.loadrt
    assert "loadrt conv_bit_float names=conv-heater_fan_heatbreak_cooling_fan" in fragment.loadrt
    assert "loadrt scale names=scale-heater_fan_heatbreak_cooling_fan" in fragment.loadrt

    assert "setp wcomp-heater_fan_heatbreak_cooling_fan.min 60.0" in fragment.setp
    assert "setp wcomp-heater_fan_heatbreak_cooling_fan.max 999.0" in fragment.setp
    # fan_speed (0.0-1.0, Klipper units) -> percent (this compiler's
    # own remora.SP.N convention, matching heater.md's PID CVmax /
    # watermark scale.gain defaults, both 100.0).
    assert "setp scale-heater_fan_heatbreak_cooling_fan.gain 80.0" in fragment.setp

    assert "net extruder-PV => wcomp-heater_fan_heatbreak_cooling_fan.in" in wires(fragment)
    assert "net heater_fan_heatbreak_cooling_fan-SP <= scale-heater_fan_heatbreak_cooling_fan.out" in wires(fragment)

    [request] = fragment.requests
    assert request.signal == "heater_fan_heatbreak_cooling_fan-SP"
    assert request.role is PinRole.ANALOG_OUT
    assert request.pin.pin_id == "PA9"


def test_heater_fan_defaults_match_klippers_own_documented_defaults():
    fan = {
        "id": "heater_fan",
        "pin": "PA9",
        "kind": "heater",
        "heater": "heater_extruder",
    }
    fragment = _fan_fragment(
        fan, {"heater_extruder": _HEATER}, {"extruder": _SENSOR}
    )
    assert "setp wcomp-heater_fan.min 50.0" in fragment.setp  # heater_temp default
    assert "setp scale-heater_fan.gain 100.0" in fragment.setp  # fan_speed 1.0 -> 100%


def test_heater_fan_with_no_matching_heater_is_an_honest_gap():
    fan = {"id": "heater_fan", "pin": "PA9", "kind": "heater", "heater": "ghost"}
    fragment = _fan_fragment(fan, {}, {})
    assert fragment.requests == []
    assert wires(fragment) == []


def test_heater_fan_whose_heater_has_no_sensor_is_an_honest_gap():
    """Nothing to gate the fan on — the referenced heater declares no
    sensor at all, matching HeaterHalMapper's own "no sensor means no
    -PV signal" contract."""
    fan = {"id": "heater_fan", "pin": "PA9", "kind": "heater", "heater": "heater_bed"}
    fragment = _fan_fragment(
        fan, {"heater_bed": {"id": "heater_bed"}}, {}
    )
    assert fragment.requests == []
    assert wires(fragment) == []


def test_controller_fan_runs_with_the_motors_then_idles():
    fragment = _fan_fragment({"id": "cf", "pin": "PE6", "kind": "controller", "fan_speed": 1.0,
                              "idle_speed": 0.5, "idle_timeout": 30}, {}, {})
    assert "loadrt timedelay names=idle-cf" in fragment.loadrt
    assert "setp idle-cf.off-delay 30" in fragment.setp
    assert "setp sum-cf.gain0 50" in fragment.setp and "setp sum-cf.gain1 50" in fragment.setp
    assert "net cf-motors motion.motion-enabled => idle-cf.in conv-cf.in" in wires(fragment)
    assert "net cf-SP <= sum-cf.out" in wires(fragment)
    [request] = fragment.requests
    assert request.signal == "cf-SP" and request.pin.pin_id == "PE6"


def test_temperature_fan_is_a_watermark_on_its_own_sensor():
    fan = {"id": "tf", "pin": "PE0", "kind": "temperature", "sensor": "host", "target_temp": 50,
           "max_delta": 3, "min_speed": 0.2, "max_speed": 1.0}
    fragment = _fan_fragment(fan, {}, {"host": {"id": "host", "pin": "rpi-monitor.cpu-temp",
                                                "type": "temperature_host"}})
    assert "setp comp-tf.in0 50" in fragment.setp and "setp comp-tf.hyst 6" in fragment.setp
    assert "setp scale-tf.gain 80" in fragment.setp and "setp scale-tf.offset 20" in fragment.setp
    assert "net host-PV => comp-tf.in1" in wires(fragment) and "net tf-SP <= scale-tf.out" in wires(fragment)
    assert _fan_fragment(fan, {}, {}).nets == []  # no such sensor: nothing wired
