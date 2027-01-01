"""Remora CAN expansion end to end: ``[mcu toolhead] connection:
remora-can`` in the ``.cfg`` -> ``hardware.json`` -> the hub's
``config.txt`` ``"CAN"`` block and the E-stop chain in machine.hal
(Remora-m8p ``CAN_PROTOCOL.md``)."""
from __future__ import annotations

import re
import json

import pytest

from MachineConfigParser import InvalidValueError, MachineConfigParser
from services.halcompiler import compile_machine_hal, validate_machine
from services.halcompiler.HalAssembler import HalAssembler
from services.machineconfig.hardware_json_generator import build_hardware_json
from tests.hal_wires import mapped, wires

CFG = """
[mcu]
connection: remora-spi
board: BTT MANTA M8P
{hub}

[mcu toolhead]
connection: remora-can
canbus_uuid: 0E0D81E4210C
{node}

[machine]
kinematics: cartesian
max_velocity: 300
max_accel: 3000

[stepper_x]
step_pin: PF13
dir_pin: PF12
enable_pin: !PF14
endstop_pin: toolhead:^PB9
position_endstop: 0
position_max: 200

[estop]
{estop}
"""


def _payload(tmp_path, hub="", node="", estop=""):
    cfg = tmp_path / "machine.cfg"
    cfg.write_text(CFG.format(hub=hub, node=node, estop=estop), encoding="utf-8")
    return json.loads(json.dumps(build_hardware_json(MachineConfigParser().parse(cfg), "can")))


def _assemble(payload):
    fragment = HalAssembler(payload).assemble()
    return fragment, json.loads(fragment.files["config_mcu.txt"])


def test_node_modules_go_into_the_hubs_can_block(tmp_path):
    payload = _payload(tmp_path, hub="can_bitrate: 500000")
    fragment, config = _assemble(payload)

    assert "config_toolhead.txt" not in fragment.files  # a node has no SD card
    can = config["CAN"]
    assert (can["Bitrate"], can["Status Bit"]) == (500000, 15)
    [node] = can["Nodes"]
    assert (node["UUID"], node["Node"], node["Comment"], node["Mandatory"]) == (
        "0e0d81e4210c", 1, "toolhead", "True",
    )
    # The endstop: hub bit 0, node dialect (Modifier instead of `^`), Lost State always Low.
    [module] = node["Modules"]
    assert (module["Pin"], module["Modifier"], module["Mode"], module["Data Bit"], module["Lost State"]) == (
        "PB_9", "Pull Up", "Input", 0, "Low",
    )
    assert not any(m.get("Pin") == "^PB_9" for m in config["Modules"])


def test_status_bit_latches_estop_when_a_mandatory_node_is_lost(tmp_path):
    text = compile_machine_hal(_payload(tmp_path))
    assert "net can-fault <= remora.input.15.not" in wires(text)
    assert "net can-fault => estop-latch.0.fault-in" in wires(text)
    assert "net estop-ext <= estop-latch.0.ok-out => iocontrol.0.emc-enable-in" in wires(text)
    assert "net remora-status <= remora.SPI-status => iocontrol.0.emc-enable-in" not in wires(text)


def test_status_bit_and_a_physical_fault_pin_are_ored(tmp_path):
    payload = _payload(tmp_path, hub="can_status_bit: 7", estop="fault_pin: toolhead:PB8")
    text = compile_machine_hal(payload)
    assert re.search(r"^loadrt or2 names=.*\bestop-fault-or\b", text, re.M)
    assert "net can-fault <= remora.input.07.not" in wires(text)
    assert "net estop-fault => estop-fault-or.in0" in wires(text)
    assert "net can-fault => estop-fault-or.in1" in wires(text)
    assert "net estop-fault-any <= estop-fault-or.out => estop-latch.0.fault-in" in wires(text)
    # Exactly one latch chain: the node's fault pin did not start a second one.
    assert text.count("iocontrol.0.emc-enable-in") == 1
    assert "addf estop-fault-or servo-thread" in text


def test_inputs_skip_the_status_bit(tmp_path):
    payload = _payload(tmp_path, hub="can_status_bit: 0")
    _fragment, config = _assemble(payload)
    assert config["CAN"]["Nodes"][0]["Modules"][0]["Data Bit"] == 1


def test_optional_nodes_need_no_status_bit(tmp_path):
    payload = _payload(tmp_path, node="mandatory: false")
    _fragment, config = _assemble(payload)
    assert "Status Bit" not in config["CAN"]
    assert config["CAN"]["Nodes"][0]["Mandatory"] == "False"
    assert "can-fault" not in compile_machine_hal(payload)


def test_a_node_output_is_always_safe_low(tmp_path):
    payload = _payload(tmp_path, estop="out_pin: toolhead:PB8")
    _fragment, config = _assemble(payload)
    out = next(m for m in config["CAN"]["Nodes"][0]["Modules"] if m["Mode"] == "Output")
    assert (out["Pin"], out["Data Bit"], out["Safe State"]) == ("PB_8", 0, "Low")
    assert "Lost State" not in out


NODE_JOINT = (
    "\n[stepper_y]\nstep_pin: toolhead:PD0\ndir_pin: toolhead:PD1\nenable_pin: !toolhead:PD2\n"
    "position_endstop: 0\nposition_max: 200\n"
)


def test_a_node_joint_is_a_stepgen_in_the_node_entry_and_a_hub_joint_in_hal(tmp_path):
    payload = _payload(tmp_path, estop=NODE_JOINT)
    assert not [d for d in validate_machine(payload) if d.is_error]

    fragment, config = _assemble(payload)
    [stepgen] = [m for m in config["CAN"]["Nodes"][0]["Modules"] if m["Type"] == "Stepgen"]
    assert stepgen == {
        "Type": "Stepgen", "Comment": "stepper_y", "Joint Number": 1,
        "Step Pin": "PD_0", "Direction Pin": "PD_1", "Enable Pin": "PD_2",
    }
    # Not a Stepgen of the hub itself — only stepper_x is.
    assert [m["Joint Number"] for m in config["Modules"] if m.get("Type") == "Stepgen"] == [0]
    # LinuxCNC sees no difference: the joint is the hub's remora.joint.1.
    assert "net j1pos-cmd joint.1.motor-pos-cmd => remora.joint.1.pos-cmd" in wires(fragment)


def test_a_machine_whose_first_joint_is_on_a_node_still_compiles_as_remora(tmp_path):
    cfg = tmp_path / "machine.cfg"
    cfg.write_text(
        "[mcu]\nconnection: remora-spi\n\n[mcu toolhead]\nconnection: remora-can\n"
        "canbus_uuid: 0e0d81e4210c\n" + NODE_JOINT.replace("stepper_y", "stepper_x") + "\n[estop]\n",
        encoding="utf-8",
    )
    payload = json.loads(json.dumps(build_hardware_json(MachineConfigParser().parse(cfg), "can")))
    text = compile_machine_hal(payload)
    assert "loadrt remora-spi" in text
    assert "remora.joint.0.pos-cmd" in text


def test_a_node_runs_at_most_two_joints(tmp_path):
    payload = _payload(tmp_path, estop=NODE_JOINT)
    node_joint = next(j for j in payload["joints"] if j["id"] == "stepper_y")
    for n, name in ((2, "stepper_z"), (3, "stepper_a")):
        payload["joints"].append(dict(node_joint, id=name, joint_number=n))
    codes = [d for d in validate_machine(payload) if d.code == "E_CAN_NODE_JOINT"]
    assert len(codes) == 1 and codes[0].where == "toolhead"


def test_a_node_joint_needs_all_its_pins_on_that_node(tmp_path):
    payload = _payload(tmp_path, estop=NODE_JOINT.replace("toolhead:PD1", "PG1"))
    assert "E_CAN_NODE_JOINT" in _codes(payload)


def test_a_tmc_uart_on_a_node_is_a_tmc2209_module_in_the_node_entry(tmp_path):
    payload = _payload(
        tmp_path,
        estop=NODE_JOINT + "\n[tmc2209 stepper_y]\nuart_pin: toolhead:PA15\nrun_current: 0.8\n",
    )
    assert not [d for d in validate_machine(payload) if d.is_error]

    _fragment, config = _assemble(payload)
    [tmc] = [m for m in config["CAN"]["Nodes"][0]["Modules"] if m["Type"] == "TMC2209"]
    assert (tmc["RX pin"], tmc["Current"], tmc["Microsteps"]) == ("PA_15", 800, 16)
    assert "Name" not in tmc and "Thread" not in tmc
    assert not any(m.get("Type") == "TMC2209" for m in config["Modules"])


def test_a_node_configures_at_most_two_tmc_drivers(tmp_path):
    payload = _payload(tmp_path, estop=NODE_JOINT + "\n[tmc2209 stepper_y]\nuart_pin: toolhead:PA15\n")
    driver = next(d for d in payload["drivers"] if d.get("uart_pin") == "toolhead:PA15")
    payload["drivers"] += [dict(driver, id="d2", uart_pin="toolhead:PA14"),
                           dict(driver, id="d3", uart_pin="toolhead:PA13")]
    errors = [d for d in validate_machine(payload) if d.code == "E_CAN_NODE_PIN"]
    assert len(errors) == 1 and errors[0].where == "toolhead"


NODE_BED = (
    "\n[heater_bed]\nheater_pin: toolhead:PB13\nsensor_type: Generic 3950\n"
    "sensor_pin: toolhead:PA3\ncontrol: pid\npid_Kp: 22\npid_Ki: 1\npid_Kd: 100\n"
    "min_temp: 0\nmax_temp: 120\n"
)


def test_a_node_thermistor_and_heater_are_a_temperature_and_a_slow_pwm(tmp_path):
    payload = _payload(tmp_path, estop=NODE_BED)
    assert not [d for d in validate_machine(payload) if d.is_error]

    _fragment, config = _assemble(payload)
    modules = config["CAN"]["Nodes"][0]["Modules"]
    [temp] = [m for m in modules if m["Type"] == "Temperature"]
    assert (temp["PV[i]"], temp["Thermistor"]["Pin"], temp["Thermistor"]["beta"]) == (0, "PA_3", 3950)
    [heater] = [m for m in modules if m["Type"] == "PWM"]
    assert heater == {
        "Type": "PWM", "Comment": "heater_bed", "SP[i]": 0, "PWM Pin": "PB_13",
        "Period us": 100000, "Safe Duty": 0,
    }
    assert all("Name" not in m and "Thread" not in m for m in modules)
    assert not any(m.get("Type") == "PWM" for m in config["Modules"])

    text = compile_machine_hal(payload)
    assert "net heater_bed-heater-SP => remora.SP.0" in wires(text)
    assert "net bed-PV <= remora.PV.0" in wires(text)
    assert "pwmgen" not in text


def test_node_fans_are_pwm_and_only_the_hotend_fan_stays_on_when_safe(tmp_path):
    fans = (
        NODE_BED
        + "\n[fan]\npin: toolhead:PA0\n"
        + "\n[heater_fan hotend_fan]\npin: toolhead:PA1\nheater: heater_bed\n"
    )
    payload = _payload(tmp_path, estop=fans)
    assert not [d for d in validate_machine(payload) if d.is_error]

    _fragment, config = _assemble(payload)
    pwm = {m["PWM Pin"]: m for m in config["CAN"]["Nodes"][0]["Modules"] if m["Type"] == "PWM"}
    assert (pwm["PA_0"]["Period us"], pwm["PA_0"]["Safe Duty"]) == (10000, 0)
    assert (pwm["PA_1"]["Period us"], pwm["PA_1"]["Safe Duty"]) == (10000, 100)
    # SP numbers are one space across the hub and its nodes.
    assert sorted(m["SP[i]"] for m in pwm.values()) == [0, 1, 2]


def test_a_node_makes_at_most_four_pwm_outputs(tmp_path):
    payload = _payload(tmp_path, estop=NODE_BED)
    payload["fans"] += [{"id": f"f{n}", "pin": f"toolhead:PA{n}", "kind": "part"} for n in (4, 5, 6, 7)]
    errors = [d for d in validate_machine(payload) if d.code == "E_CAN_NODE_PIN"]
    assert len(errors) == 1 and errors[0].where == "toolhead"


def test_a_node_thermistor_needs_a_known_ntc_curve(tmp_path):
    payload = _payload(tmp_path, estop=NODE_BED.replace("Generic 3950", "PT1000"))
    errors = [d for d in validate_machine(payload) if d.code == "E_CAN_NODE_PIN"]
    assert len(errors) == 1 and "PT1000" in errors[0].message


def test_a_node_reads_at_most_four_thermistors(tmp_path):
    payload = _payload(tmp_path, estop=NODE_BED)
    sensor = payload["temperature_sensors"][0]
    payload["temperature_sensors"] += [
        dict(sensor, id=f"t{n}", pin=f"toolhead:PA{n}") for n in (4, 5, 6, 7)
    ]
    errors = [d for d in validate_machine(payload) if d.code == "E_CAN_NODE_PIN"]
    assert len(errors) == 1 and errors[0].where == "toolhead"


# -- validation ----------------------------------------------------------- #


def _codes(payload):
    return {d.code for d in validate_machine(payload)}


def test_a_spindle_on_a_node_is_rejected(tmp_path):
    payload = _payload(tmp_path)
    payload["tools"] = [{"id": "spindle", "type": "spindle", "run_pin": "toolhead:PA0"}]
    assert "E_CAN_NODE_PIN" in _codes(payload)


def test_endstops_and_estop_pins_on_a_node_are_fine(tmp_path):
    payload = _payload(tmp_path, estop="fault_pin: toolhead:PB8\nout_pin: toolhead:PB7")
    assert not {c for c in _codes(payload) if c.startswith("E_CAN")}


def test_a_node_without_a_hub_is_rejected(tmp_path):
    payload = _payload(tmp_path, node="can_hub: nowhere")
    assert "E_CAN_NO_HUB" in _codes(payload)


def test_duplicate_uuids_and_node_numbers_are_rejected(tmp_path):
    payload = _payload(tmp_path, node="can_node: 2")
    twin = dict(payload["mcus"][1], id="second")
    payload["mcus"].append(twin)
    assert {"E_CAN_DUPLICATE_UUID", "E_CAN_NODE_NUMBER"} <= _codes(payload)


@pytest.mark.parametrize("node, key", [
    ("canbus_uuid: nothex", "canbus_uuid"),
    ("can_node: 16", "can_node"),
    ("mandatory: maybe", "mandatory"),
    ("lost_state: high", "lost_state"),  # not a key: every pin falls back to Low
])
def test_node_keys_are_checked(tmp_path, node, key):
    cfg = (CFG.format(hub="", node=node, estop="")
           .replace("canbus_uuid: 0E0D81E4210C\ncanbus_uuid: nothex", "canbus_uuid: nothex"))
    path = tmp_path / "machine.cfg"
    path.write_text(cfg, encoding="utf-8")
    with pytest.raises(Exception, match=key):
        MachineConfigParser().parse(path)


def test_can_keys_belong_to_their_side(tmp_path):
    path = tmp_path / "machine.cfg"
    path.write_text(CFG.format(hub="canbus_uuid: 0e0d81e4210c", node="", estop=""), encoding="utf-8")
    with pytest.raises(InvalidValueError, match="canbus_uuid"):
        MachineConfigParser().parse(path)


def test_three_faults_are_ored_in_a_chain():
    """[estop] fault_pin, the CAN status bit and the heaters' faults: one
    latch, the three ORed (or2 chain)."""
    from models.machineconfig.HalFragmentModels import RouterMcu
    from models.machineconfig.HardwareJsonModels import McuInfo
    from services.halcompiler.mcus.RemoraRouterMapper import RemoraRouterMapper

    mcu = McuInfo.model_validate({"id": "mcu", "connection": "remora-spi"})
    fragment = mapped(
        RemoraRouterMapper.base_fragment,
        RouterMcu(mcu=mcu, can_status_bit=7, estop_fault=True, heater_fault=True))
    assert fragment.loadrt[-2:] == ["loadrt or2 names=estop-fault-or", "loadrt or2 names=estop-fault-or-2"]
    assert "net estop-fault => estop-fault-or.in0" in wires(fragment)
    assert "net can-fault => estop-fault-or.in1" in wires(fragment)
    assert "net estop-fault-or-out-1 <= estop-fault-or.out => estop-fault-or-2.in0" in wires(fragment)
    assert "net heater-fault => estop-fault-or-2.in1" in wires(fragment)
    assert "net estop-fault-any <= estop-fault-or-2.out => estop-latch.0.fault-in" in wires(fragment)
    only_heaters = mapped(RemoraRouterMapper.base_fragment, RouterMcu(mcu=mcu, heater_fault=True))
    assert "net heater-fault => estop-latch.0.fault-in" in wires(only_heaters)
    assert not any("or2" in line for line in only_heaters.loadrt)
