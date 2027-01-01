"""[io_stepper NAME]: a motor on an [io_board] that macros move
(parsing, pin rules, HAL, INI, several boards)."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from core import motion_io
from MachineConfigParser import ConfigValidationError, InvalidValueError, MachineConfigParser
from models.machineconfig.HardwareRecords import HardwareRecords
from services.halcompiler import compile_machine_hal, render_webgui_connections, validate_machine
from services.machineconfig.hardware_json_generator import build_hardware_json
from services.machinetemplates.ini_template_generator import render_ini_template
from tests.hal_wires import wires

PRINTER = Path("tests/fixtures/profiles/full_klipper.cfg").read_text()
BOARD = "\n[io_board ams]\nserial: /dev/ttyUSB0\n"
AMS = (
    "\n[input_pin toolhead_filament]\npin: ^PG11\n"
    "\n[ams]\ntoolhead_sensor: toolhead_filament\nenable_pin: !ams:PC3\n"
    "\n[ams_slot 0]\nstep_pin: ams:PC2\ndir_pin: ams:PB9\n"
    "\n[ams_slot 1]\nstep_pin: ams:PB8\ndir_pin: ams:PB7\n"
)
REWIND = (
    "\n[io_stepper rewind]\nstep_pin: ams:PB6\ndir_pin: ams:PB5\nenable_pin: !ams:PC3\n"
    "rotation_distance: 500\nmicrosteps: 16\naccel: 500\n"
)
SHARED = "\n[duplicate_pin_override]\npins: ams:PC3\n"
DOOR = (
    "\n[io_board box]\nserial: /dev/ttyUSB1\n"
    "\n[input_pin door_closed]\npin: ^!box:PA5\n"
    "\n[io_stepper door]\nstep_pin: box:PC2\ndir_pin: !box:PB9\nrotation_distance: 360\naccel: 200\n"
    "stop_sensor: door_closed\n"
)


def _payload(cfg: str):
    return build_hardware_json(MachineConfigParser().parse_string(PRINTER + cfg), "m")


def _errors(cfg: str) -> list[str]:
    return [d.code for d in validate_machine(_payload(cfg)) if d.is_error]


def test_beside_the_ams_with_the_shared_enable_pin():
    payload = _payload(BOARD + AMS + REWIND + SHARED)
    hal = compile_machine_hal(payload)
    # every motor names the shared pin to the board
    assert "--motor=ams-slot-0=PC_2,PB_9,PC_3:0:0:" in hal
    assert "--motor=ams-slot-1=PB_8,PB_7,PC_3:0:1:" in hal
    assert "--motor=io-stepper-rewind=PB_6,PB_5,PC_3:0:10:6.4:500" in hal
    assert "--others" not in hal and hal.count("loadusr -Wn io-") == 1
    # nothing else in machine.hal changes
    without = compile_machine_hal(_payload(BOARD + AMS))
    assert hal.replace(" --motor=io-stepper-rewind=PB_6,PB_5,PC_3:0:10:6.4:500", "") == without


def test_without_an_ams():
    payload = _payload(BOARD + REWIND)
    assert not [d for d in validate_machine(payload) if d.is_error]
    hal = compile_machine_hal(payload)
    assert "net io-move-start motion.digital-out-08 => io-ams.cmd.start" in wires(hal)
    assert "net io-abort io-abort-or.out => io-ams.abort" in wires(hal)
    assert "net user-enable-out => io-ams.enable" in wires(hal)
    assert re.search(r"net user-enable-out .*iocontrol\.0\.user-enable-out", hal)
    assert "ams" not in render_webgui_connections(payload)


def test_the_motor_number_is_in_the_ini_by_name():
    steppers = HardwareRecords.io_steppers(_payload(BOARD + REWIND + DOOR))
    assert [m.motor_id for m in steppers] == [motion_io.IO_STEPPER_FIRST_MOTOR, motion_io.IO_STEPPER_FIRST_MOTOR + 1]
    assert "[IO_STEPPER]\nREWIND = 10\nDOOR = 11\n" in render_ini_template("m", [], io_steppers=steppers)
    assert "[IO_STEPPER]" not in render_ini_template("m", [])


def _group(pattern: str, text: str) -> str:
    found = re.search(pattern, text)
    assert found, pattern
    return found[1]


def test_a_stop_sensor_that_shares_its_pin_stays_connected():
    twin = "\n[input_pin twin]\npin: ^!box:PA5\n[duplicate_pin_override]\npins: box:PA5\n"
    hal = compile_machine_hal(_payload(twin + DOOR))
    signal = _group(r"net (\S+) .*=> .*io-box\.io-stepper-door\.stop-ext", hal)
    assert f"net {signal} io-box.pa5.in" in hal


def _results(hal: str, boards: dict[str, dict[str, float]]) -> dict[str, float]:
    """The gates between the boards' cmd pins and motion, evaluated."""
    signals = {words[1]: words[2] for words in (line.split() for line in hal.splitlines())
               if words[:1] == ["net"] and len(words) > 3 and words[3] == "=>" and "." in words[2]}
    writer = {reader: signals[words[1]] for words in (line.split() for line in hal.splitlines())
              if words[:1] == ["net"] and words[1] in signals for reader in words[4:]}

    def value(pin: str) -> float:
        comp, name = pin.split(".", 1)
        if name.startswith("cmd."):
            return boards[comp][name[4:]]
        if comp == "io-none-done":
            return not value(writer["io-none-done.in"])
        a, b = value(writer[f"{comp}.in0"]), value(writer[f"{comp}.in1"])
        kind = _group(rf"loadrt (\w+) names=\S*\b{comp}\b", hal)
        return {"and2": a and b, "or2": a or b, "sum2": a + b}[kind]

    return {
        "set": value(writer["io-done.set"]), "reset": value(writer["io-done.reset"]),
        "error": value(writer["motion.digital-in-09"]), "on-sensor": value(writer["motion.digital-in-10"]),
        "moved": value(writer["motion.analog-in-08"]), "error-code": value(writer["motion.analog-in-09"]),
    }


@pytest.mark.parametrize("third", [False, True])
def test_motors_on_several_boards_share_the_command_channel(third: bool):
    extra = DOOR.replace("box", "lid").replace("door", "lid").replace("USB1", "USB2") if third else ""
    hal = compile_machine_hal(_payload(BOARD + AMS + REWIND + SHARED + DOOR + extra))
    assert hal.count("--others=") == 2 + third and hal.count("--others=all") == 1 + third
    assert _group(r"--others=(\S+)", hal) == ("11,12" if third else "11")
    assert "net door_closed-in => io-box.io-stepper-door.stop-ext" in wires(hal)
    for once in ("addf io-abort-or", "=> io-abort-or.in0", "addf io-done"):
        assert hal.count(once) == 1, once
    assert len(re.findall(r"^loadrt or2 names=\S*\bio-abort-or\b", hal, re.M)) == 1
    # one writer per signal, every pin on one signal
    pins = [(w, words[1]) for words in (line.split() for line in hal.splitlines()) if words[:1] == ["net"]
            for w in words[2:] if "." in w]
    assert len({pin for pin, _ in pins}) == len(set(pins))

    idle = {"done": True, "error": False, "on-sensor": False, "moved": 0.0, "error-code": 0.0}
    names = ["io-ams", "io-box", *(["io-lid"] if third else [])]
    for owner in names:
        boards = {name: dict(idle) for name in names}
        assert _results(hal, boards)["set"]
        boards[owner] = {"done": False, "error": True, "on-sensor": True, "moved": -7.5, "error-code": 3.0}
        got = _results(hal, boards)
        assert (got["set"], got["reset"]) == (False, False)  # some boards: done stays as it was
        assert (got["error"], got["on-sensor"], got["moved"], got["error-code"]) == (True, True, -7.5, 3.0)
    assert _results(hal, {name: {**idle, "done": False} for name in names})["reset"]


@pytest.mark.parametrize("cfg, codes", [
    (BOARD + AMS + REWIND, ["E_PIN_CONFLICT", "E_PIN_CONFLICT"]),  # shared, but not listed
    (BOARD + AMS + REWIND + SHARED, []),
    (BOARD + AMS + REWIND.replace("!ams:PC3", "ams:PC3") + SHARED, ["E_SHARED_ENABLE_POLARITY"] * 2),
    # the board shares nothing else, listed or not
    (BOARD + AMS + REWIND.replace("ams:PB6", "ams:PC2") + "\n[duplicate_pin_override]\npins: ams:PC3, ams:PC2\n",
     ["E_PIN_CONFLICT"]),
    (BOARD + REWIND + "\n[input_pin door]\npin: ams:PC3\n" + SHARED, ["E_PIN_CONFLICT"]),
    (BOARD + REWIND.replace("ams:PB5", "ams:PB6"), ["E_PIN_CONFLICT"]),
    (BOARD + AMS, []),
])
def test_pin_sharing(cfg: str, codes: list[str]):
    assert _errors(cfg) == codes


@pytest.mark.parametrize("cfg, error", [
    (BOARD + REWIND.replace("ams:PB6", "PB6"), InvalidValueError),
    (BOARD + DOOR + REWIND.replace("ams:PB5", "box:PB5"), InvalidValueError),
    (BOARD + REWIND.replace("ams:PB6", "gone:PB6"), ConfigValidationError),
    (BOARD + REWIND.replace("rotation_distance: 500\n", ""), InvalidValueError),
    (BOARD + REWIND + "stop_sensor: nothing\n", InvalidValueError),
    (BOARD + REWIND.replace("accel: 500", "accel: -1"), InvalidValueError),
    (BOARD + REWIND.replace("io_stepper rewind", "io_stepper Re-wind"), ConfigValidationError),
])
def test_bad_sections_are_rejected(cfg: str, error: type[Exception]):
    with pytest.raises(error):
        _payload(cfg)
