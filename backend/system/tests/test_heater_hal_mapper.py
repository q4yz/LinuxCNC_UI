"""HeaterHalMapper — thermal half of `.agent/component/heater.md` § 3
(and `exturder.md`'s "identical, not repeated" thermal half).

Facts asserted here are quoted from `machine_config/example/ender3/
3Dprinter.hal`'s real bed and extruder-0 `PIDcontroller` sections, not
invented.
"""

from __future__ import annotations

from models.machineconfig.HalFragmentModels import PinRole
from services.halcompiler.components.HeaterHalMapper import HeaterHalMapper
from models.machineconfig.HardwareJsonModels import Fan, TemperatureSensor, Tool
from tests.hal_wires import connected, mapped, wires


def _heater_fragment(heater, sensor, fan):
    """The mapper takes typed records; the fixtures stay readable dicts."""
    return mapped(
        HeaterHalMapper.to_fragment,
        Tool.model_validate({"type": "extruder", **heater}),
        TemperatureSensor.model_validate(sensor) if sensor is not None else None,
        Fan.model_validate(fan) if fan is not None else None,
    )


def _pid_tune_lines(heater):
    from services.halcompiler.components.HeaterWebguiMapper import HeaterWebguiMapper

    return connected(HeaterWebguiMapper.connect_pid_tune, Tool.model_validate({"type": "extruder", **heater}))


BED = {"id": "heater_bed", "type": "heated_bed", "sensor": "bed", "heater_pin": "PB7", "control": "pid"}
BED_SENSOR = {"id": "bed", "pin": "PA0"}


def test_pid_loop_matches_the_reference_machine_shape():
    fragment = _heater_fragment(BED, BED_SENSOR, None)

    assert "loadrt PIDcontroller names=PID-heater_bed" in fragment.loadrt
    assert "net heater_bed-heat-ok => PID-heater_bed.auto" in wires(fragment)
    assert "net heater_bed-SP => PID-heater_bed.SP" in wires(fragment)
    assert "net bed-PV => PID-heater_bed.PV" in wires(fragment)
    assert "net heater_bed-pid-CV PID-heater_bed.CV => tune-heater_bed.in0" in wires(fragment)
    assert "net heater_bed-loop-CV <= tune-heater_bed.out" in wires(fragment)
    assert "net heater_bed-tune tune-ok-heater_bed.out => tune-heater_bed.sel" in wires(fragment)
    # the loop's output reaches the board only through the safety component
    assert "net heater_bed-loop-CV => heater-heater_bed.cv-in" in wires(fragment)
    assert "net heater_bed-heater-SP <= heater-heater_bed.cv-out" in wires(fragment)


def test_pid_setp_block_references_the_ini_section_by_full_tool_id():
    """The section name is the tool's own id, uppercased — not a
    LinuxCNC-style `BED`/`EXT0` abbreviation. Two reasons: it reads as
    "temperature control" generically (heater.md), and it's unique by
    construction for multiple heaters/extruders since `tools[].id`
    already has to be (`ini_template_generator.heater_ini_section` is
    the one shared function both the HAL and INI sides use)."""
    fragment = _heater_fragment(BED, BED_SENSOR, None)
    assert "setp PID-heater_bed.pOnM [HEATER_BED]PID_PONM" in fragment.setp
    assert "setp PID-heater_bed.direction [HEATER_BED]PID_DIR" in fragment.setp
    assert "setp PID-heater_bed.SPmax [HEATER_BED]PID_SPMAX" in fragment.setp
    assert "setp PID-heater_bed.CVmax [HEATER_BED]PID_CVMAX" in fragment.setp


def test_pid_compute_is_addf_on_servo_thread():
    fragment = _heater_fragment(BED, BED_SENSOR, None)
    addf = next(a for a in fragment.addf if a.func == "PID-heater_bed.compute")
    assert addf.thread == "servo-thread"


def test_a_second_extruder_gets_its_own_distinct_ini_section():
    """No separate numbering scheme needed — the tool id is already
    unique (`heater.md` § 2's `E_HEATER_ID_COLLISION`), so the derived
    section is too."""
    extruder = dict(BED, id="heater_extruder", sensor="extruder")
    fragment = _heater_fragment(extruder, {"id": "extruder", "pin": "PA1"}, None)
    assert "setp PID-heater_extruder.KP [HEATER_EXTRUDER]PID_KP" in fragment.setp

    second = dict(BED, id="heater_extruder_test", sensor="extruder_test")
    fragment = _heater_fragment(second, {"id": "extruder_test", "pin": "PA2"}, None)
    assert "setp PID-heater_extruder_test.KP [HEATER_EXTRUDER_TEST]PID_KP" in fragment.setp


def test_watermark_loop_uses_a_comp_block_not_pid():
    heater = dict(BED, control="watermark")
    fragment = _heater_fragment(heater, BED_SENSOR, None)

    assert "loadrt comp names=comp-heater_bed" in fragment.loadrt
    assert not any("PIDcontroller" in line for line in fragment.loadrt)
    assert "setp comp-heater_bed.hyst 2.0" in fragment.setp
    assert "net bed-PV => comp-heater_bed.in0" in wires(fragment)
    assert "net heater_bed-SP => comp-heater_bed.in1" in wires(fragment)


def test_watermark_loop_converts_the_comparator_bit_to_a_duty_float():
    """`comp.out` is a HAL bit; `<id>-heater-SP` is routed straight
    into `remora.SP.N`, a float duty-cycle channel — linking a bit pin
    to a float pin is a HAL load-time type error. `conv_bit_float`
    (the same idiom `fan.md`'s `kind: heater` gating already uses)
    plus a `scale` stage fixes it, landing "on" at `max_power` percent
    so it matches the PID branch's own `CVmax` convention."""
    heater = dict(BED, control="watermark")
    fragment = _heater_fragment(heater, BED_SENSOR, None)

    assert "loadrt conv_bit_float names=conv-heater_bed" in fragment.loadrt
    assert "loadrt scale names=duty-heater_bed" in fragment.loadrt
    assert "setp duty-heater_bed.gain 100.0" in fragment.setp
    assert "net heater_bed-heat-bit comp-heater_bed.out => heat-gate-heater_bed.in0" in wires(fragment)
    assert "net heater_bed-heat-ok => heat-gate-heater_bed.in1" in wires(fragment)
    assert "net heater_bed-heat-on heat-gate-heater_bed.out => conv-heater_bed.in" in wires(fragment)
    assert "net heater_bed-heat-frac conv-heater_bed.out => duty-heater_bed.in" in wires(fragment)
    assert "net heater_bed-loop-CV <= duty-heater_bed.out" in wires(fragment)
    assert "net heater_bed-heater-SP <= heater-heater_bed.cv-out" in wires(fragment)
    # The old direct bit->float link must be gone, not just supplemented.
    assert not any("comp-heater_bed.out" in n and "heater-SP" in n for n in wires(fragment))


def test_watermark_duty_ceiling_honours_max_power():
    heater = dict(BED, control="watermark", max_power=0.8)  # Klipper: 0.0-1.0
    fragment = _heater_fragment(heater, BED_SENSOR, None)
    assert "setp duty-heater_bed.gain 80.0" in fragment.setp


def test_heater_pin_is_requested_as_analog_out():
    fragment = _heater_fragment(BED, BED_SENSOR, None)
    request = next(r for r in fragment.requests if r.signal == "heater_bed-heater-SP")
    assert request.role is PinRole.ANALOG_OUT
    assert request.pin.pin_id == "PB7"


def test_sensor_pin_is_requested_as_analog_in():
    fragment = _heater_fragment(BED, BED_SENSOR, None)
    request = next(r for r in fragment.requests if r.signal == "bed-PV")
    assert request.role is PinRole.ANALOG_IN
    assert request.pin.pin_id == "PA0"


def test_a_heater_without_a_sensor_still_compiles():
    """A tool can declare no sensor yet — the loop just runs open-loop."""
    fragment = _heater_fragment(BED, None, None)
    assert not any("-PV" in n for n in wires(fragment))
    assert not any(r.role is PinRole.ANALOG_IN for r in fragment.requests)
    # The setpoint/output wiring is unaffected.
    assert "net heater_bed-SP => PID-heater_bed.SP" in wires(fragment)


def test_referenced_fan_is_a_plain_analog_out_passthrough():
    """Matches the reference machine: `ext0-cooling-SP => remora.SP.2`,
    no temperature gating — `fan.md`'s richer `kind: heater` behaviour
    needs schema fields `fans[]` doesn't carry yet."""
    heater = dict(BED, fan="fan_heater_bed")
    fan = {"id": "fan_heater_bed", "pin": "PB1"}
    fragment = _heater_fragment(heater, BED_SENSOR, fan)

    request = next(r for r in fragment.requests if r.signal == "fan_heater_bed-SP")
    assert request.role is PinRole.ANALOG_OUT
    assert request.pin.pin_id == "PB1"
    assert request.owner == "heater_bed"


def test_no_fan_reference_means_no_fan_request():
    fragment = _heater_fragment(BED, BED_SENSOR, None)
    assert not any(r.signal.endswith("-SP") and r.owner == "heater_bed" and "heater-SP" not in r.signal for r in fragment.requests)


def test_a_fan_referenced_but_not_resolved_is_skipped_not_crashed():
    """The assembler passes `None` when the referenced fan id isn't in
    `fans[]` — validated input wouldn't hit this, but the mapper must
    not blow up on it either."""
    heater = dict(BED, fan="ghost_fan")
    fragment = _heater_fragment(heater, BED_SENSOR, None)
    assert not any(r.signal == "ghost_fan-SP" for r in fragment.requests)


def test_an_estop_or_a_dead_link_turns_every_heater_off():
    """`<id>-heat-ok` (the heater component) = board answers AND machine
    out of E-stop AND no fault; the PID runs only while it holds (manual
    mode outputs 0); the component cuts its output too."""
    for control in ("pid", "watermark"):
        fragment = _heater_fragment({**BED, "control": control}, BED_SENSOR, None)
        assert "loadrt heater names=heater-heater_bed" in fragment.loadrt
        assert "net remora-status => heater-heater_bed.link-ok" in wires(fragment)
        assert "net user-enable-out => heater-heater_bed.enable" in wires(fragment)
        assert "net heater_bed-heat-ok <= heater-heater_bed.heat-ok" in wires(fragment)
    # without a sensor: no component, the plain gate
    fragment = _heater_fragment(BED, None, None)
    assert "loadrt and2 names=heat-ok-heater_bed" in fragment.loadrt
    assert "net heater_bed-heat-ok <= heat-ok-heater_bed.out" in wires(fragment)
    assert "net heater_bed-heater-SP <= tune-heater_bed.out" in wires(fragment)


def test_pid_tune_lines():
    from services.halcompiler.components.HeaterWebguiMapper import HeaterWebguiMapper

    lines = _pid_tune_lines({"id": "heater_bed", "control": "pid"})
    assert "net heater_bed-tune-enable webgui.tune-heater_bed-enable => tune-ok-heater_bed.in0" in wires(lines)
    assert "net heater_bed-tune-duty webgui.tune-heater_bed-duty => tune-heater_bed.in1" in wires(lines)
    assert _pid_tune_lines({"id": "heater_bed", "control": "watermark"}) == []


def test_min_max_temperature_and_runaway_check_in_the_heater_component():
    """min_temp / max_temp and Klipper's verify_heater (check_gain_time 60 s
    for a bed) on the component; it cuts PID, watermark and PID_CALIBRATE."""
    heater = {**BED, "min_temp": 10.0, "max_temp": 120.0, "max_power": 0.6}
    fragment = _heater_fragment(heater, BED_SENSOR, None)
    assert "setp heater-heater_bed.min-temp 10" in fragment.setp
    assert "setp heater-heater_bed.max-temp 120" in fragment.setp
    assert "setp heater-heater_bed.max-cv 60" in fragment.setp
    assert "setp heater-heater_bed.check-gain-time 60" in fragment.setp
    assert "net bed-PV => heater-heater_bed.pv" in wires(fragment)
    assert "net heater_bed-SP => heater-heater_bed.sp" in wires(fragment)
    # alone: the end of the fault chain
    assert "net heater-fault <= heater-heater_bed.fault-out" in wires(fragment)
    # without max_temp: a default, the check still runs
    extruder = mapped(
        HeaterHalMapper.to_fragment,
        Tool.model_validate({"id": "e0", "type": "extruder", "sensor": "t0", "heater_pin": "PA2"}),
        TemperatureSensor.model_validate({"id": "t0", "pin": "PA1"}), None,
        fault_in="heater-fault-heater_bed", fault_out="heater-fault-e0")
    assert "setp heater-e0.max-temp 300" in extruder.setp and "setp heater-e0.min-temp 5" in extruder.setp
    assert "setp heater-e0.check-gain-time 20" in extruder.setp
    assert "net heater-fault-heater_bed => heater-e0.fault-in" in wires(extruder)
    assert "net heater-fault-e0 <= heater-e0.fault-out" in wires(extruder)


def test_firmware_pwm_gets_on_mcu_temp_limits():
    """HalAssembler stamps Temp PV[i], Min Temp, and Max Temp onto heater PWM
    modules so Remora-OS6 enforces a hard on-MCU thermal cutoff."""
    import json
    from MachineConfigParser import MachineConfigParser
    from services.halcompiler.HalAssembler import HalAssembler
    from services.machineconfig.hardware_json_generator import build_hardware_json

    cfg = open("tests/fixtures/profiles/full_klipper.cfg").read()
    payload = build_hardware_json(MachineConfigParser().parse_string(cfg), "m")
    fragment = HalAssembler(payload).assemble()
    config = json.loads(fragment.files["config_mcu.txt"])
    modules = config["Modules"]
    temp_by_owner = {m["Comment"]: m["PV[i]"] for m in modules if m.get("Type") == "Temperature"}
    heater_pwms = [m for m in modules if m.get("Type") == "PWM" and m.get("Comment") in ("heater_extruder", "heater_bed")]
    assert heater_pwms
    for pwm in heater_pwms:
        assert "Temp PV[i]" in pwm and pwm["Temp PV[i]"] in temp_by_owner.values()
        assert pwm["Max Temp"] > 0
        assert pwm["Min Temp"] >= 0

