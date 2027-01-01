"""``[io_board NAME]`` / ``[mcu NAME] connection: io_board`` end to end:
``.cfg`` -> ``hardware.json`` -> machine.hal (`.agent/component/io_board.md`)."""
from __future__ import annotations

import json

import pytest
from MachineConfigParser import (
    InvalidValueError,
    MachineConfigParser,
    UndefinedKeywordError,
)
from models.machineconfig.HalFragmentModels import PinRequest, PinRole
from models.machineconfig.PinModels import CapabilityClass, ParsedPin
from services.halcompiler import compile_machine_hal, validate_machine
from services.halcompiler.mcus import IoBoardPinError, IoBoardRouterMapper
from tests.hal_wires import mapped, wires

CFG = """
[mcu]
connection: remora-spi

[stepper_x]
step_pin: PF13
dir_pin: PF12
position_endstop: 0
position_max: 200

[estop]

{board}

[input_pin door]
pin: ^!ams:PA1

[output_pin light]
pin: ams:PB4
"""

IO_BOARD = """
[io_board ams]
serial: /dev/serial/by-id/usb-ams-if00
baud_rate: 250000
"""


def _payload(tmp_path, board=IO_BOARD):
    cfg = tmp_path / "machine.cfg"
    cfg.write_text(CFG.format(board=board), encoding="utf-8")
    from services.machineconfig.hardware_json_generator import build_hardware_json
    return json.loads(json.dumps(build_hardware_json(MachineConfigParser().parse(cfg), "io")))


def test_io_board_section_is_an_mcu(tmp_path):
    payload = _payload(tmp_path)
    ams = next(m for m in payload["mcus"] if m["id"] == "ams")
    assert ams["connection"] == "io_board"
    assert ams["interface"] == "/dev/serial/by-id/usb-ams-if00"
    assert ams["baud_rate"] == 250000
    assert CapabilityClass.for_connection("io_board") is CapabilityClass.IO_ONLY


def test_mcu_section_with_connection_io_board_is_the_same(tmp_path):
    board = "[mcu ams]\nconnection: io_board\ninterface: /dev/ttyACM0\n"
    ams = next(m for m in _payload(tmp_path, board)["mcus"] if m["id"] == "ams")
    assert ams["connection"] == "io_board" and ams["interface"] == "/dev/ttyACM0"


@pytest.mark.parametrize("board, error", [
    ("[io_board ams]\nbaud_rate: 115200\n", InvalidValueError),  # no serial device
    ("[io_board ams]\nserial: /dev/x\nbaud_rate: -1\n", InvalidValueError),
    ("[io_board ams]\nserial: /dev/x\nparity: even\n", UndefinedKeywordError),
    ("[mcu ams]\nconnection: io_board\n", InvalidValueError),  # no interface
    ("[mcu ams]\nconnection: io_board\ninterface: /dev/x\nnode_id: 2\n", InvalidValueError),
])
def test_bad_sections_are_rejected(tmp_path, board, error):
    with pytest.raises(error):
        _payload(tmp_path, board)


def test_pins_become_one_loadusr_line_and_nets(tmp_path):
    payload = _payload(tmp_path)
    assert not [d for d in validate_machine(payload) if d.is_error]
    text = compile_machine_hal(payload)
    load = next(line for line in text.splitlines() if line.startswith("loadusr -Wn io-ams "))
    assert load.startswith("loadusr -Wn io-ams io-board ")
    assert "--name=ams" in load and "--serial=/dev/serial/by-id/usb-ams-if00" in load
    assert "--baud=250000" in load
    assert "--input=pa1=PA_1:3" in load  # invert + pull-up
    assert "--output=pb4=PB_4:0" in load
    assert "io-ams.pa1.in" in text and "io-ams.pb4.out" in text


def _request(role, pin, owner="slot1", signal="s"):
    return PinRequest(signal=signal, role=role, owner=owner,
                      pin=ParsedPin(raw=f"ams:{pin}", mcu_id="ams", pin_id=pin.lstrip("!"), invert=pin.startswith("!")))


class _Mcu:
    id = "ams_1"
    interface = "/dev/ttyACM0"
    baud_rate = None


def test_step_dir_enable_of_one_owner_are_one_motor():
    fragment = mapped(IoBoardRouterMapper.route, [
        _request(PinRole.STEP, "PA0"), _request(PinRole.DIR, "!PA1"), _request(PinRole.ENABLE, "!PC3"),
        _request(PinRole.STEP, "PB0", "slot2"), _request(PinRole.DIR, "PB1", "slot2"),
    ], mcu=_Mcu())
    (load,) = fragment.loadusr
    assert load.startswith("loadusr -Wn io-ams-1 ")  # no "_" in the component name
    assert "--motor=slot1=PA_0,PA_1,PC_3:1" in load  # dir inverted, enable active low
    assert "--motor=slot2=PB_0,PB_1,-:0" in load
    assert "--baud" not in load
    assert wires(fragment) == []


@pytest.mark.parametrize("requests", [
    [_request(PinRole.ANALOG_OUT, "PA0")],
    [_request(PinRole.STEP, "PA0")],  # no dir
    [_request(PinRole.DIGITAL_OUT, "PA0"), _request(PinRole.DIGITAL_OUT, "PA0", signal="t")],
    [_request(PinRole.DIGITAL_OUT, f"PA{i}", signal=f"s{i}") for i in range(9)],
])
def test_requests_the_board_cannot_carry(requests):
    with pytest.raises(IoBoardPinError):
        mapped(IoBoardRouterMapper.route, requests, mcu=_Mcu())


def test_no_pins_no_component():
    assert mapped(IoBoardRouterMapper.route, [], mcu=_Mcu()).loadusr == []
