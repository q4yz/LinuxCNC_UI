"""[ams] / [ams_slot <n>] as pure users of [io_board] pins:
parsing, hardware.json, HAL compilation (IoBoardRouterMapper), and webgui nets."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from MachineConfigParser import (
    InvalidValueError,
    MachineConfigParser,
    MissingRequiredKeywordError,
    UndefinedMcuError,
)
from models.machineconfig.HardwareRecords import HardwareRecords
from services.halcompiler import assemble_machine, compile_machine_hal, render_webgui_connections
from services.machineconfig.hardware_json_generator import build_hardware_json
from tests.hal_wires import wires

PRINTER = Path("tests/fixtures/profiles/full_klipper.cfg").read_text()
IO_BOARD = "\n[io_board ams]\nserial: /dev/serial/by-id/usb-ams\nbaud_rate: 250000\n"
SENSORS = "\n[input_pin toolhead_filament]\npin: ^PG11\n"
AMS = "\n[ams]\ntoolhead_sensor: toolhead_filament\nbowden_length: 700\nenable_pin: !ams:PC3\n"
SLOT0 = "\n[ams_slot 0]\nstep_pin: ams:PC2\ndir_pin: ams:PB9\nsensor_pin: ^ams:PA5\n"
SLOT1 = "\n[ams_slot 1]\nstep_pin: ams:PB8\ndir_pin: !ams:PB7\nsensor_pin: ^ams:PA6\nrotation_distance: 25\nmicrosteps: 8\n"


def _graph(cfg: str):
    return MachineConfigParser().parse_string(cfg)


def _payload(cfg: str):
    return build_hardware_json(_graph(cfg), "m")


def test_ams_reaches_hardware_json_and_routes_through_io_board():
    payload = _payload(PRINTER + IO_BOARD + SENSORS + AMS + SLOT1 + SLOT0)
    ams = payload["ams"]
    assert ams["bowden_length"] == 700.0 and ams["unload_length"] == 750.0
    assert ams["accel"] == 500.0
    assert [s["index"] for s in ams["slots"]] == [0, 1]  # sorted
    assert ams["slots"][0] == {
        "index": 0,
        "step_pin": "ams:PC2",
        "dir_pin": "ams:PB9",
        "enable_pin": "!ams:PC3",
        "sensor_pin": "^ams:PA5",
        "steps_per_mm": pytest.approx(200 * 16 / 22),
    }
    assert ams["slots"][1]["dir_pin"] == "!ams:PB7"
    assert ams["slots"][1]["steps_per_mm"] == pytest.approx(64.0)

    record = HardwareRecords.ams(payload)
    assert record is not None and record.slot_count == 2

    hal = compile_machine_hal(payload)
    assert "num_dio=16 num_aio=16" in hal
    assert "loadusr -Wn io-ams " in hal
    assert "--motor=ams-slot-0=PC_2,PB_9,PC_3:0:0:" in hal
    assert "--motor=ams-slot-1=PB_8,PB_7,PC_3:1:1:64:500" in hal
    assert "net user-enable-out => io-ams.enable" in wires(hal)
    assert "net io-ams-connected io-ams.connected => io-ams-disc.in" in wires(hal)
    assert "net io-ams-disconnected io-ams-disc.out => io-ams-disc-pause.in0" in wires(hal)
    assert "net io-abort io-abort-or.out => io-ams.abort" in wires(hal)
    assert "net io-move-start motion.digital-out-08 => io-ams.cmd.start" in wires(hal)
    assert "net io-move-done io-ams.cmd.done => motion.digital-in-08" in wires(hal)
    assert "net toolhead_filament-in => motion.digital-in-11" in wires(hal)
    assert "net toolhead_filament-in => io-ams.ams-slot-0.stop-ext" in wires(hal)

    webgui = render_webgui_connections(payload)
    assert "net io-ams-connected => webgui.ams-connected" in wires(webgui)
    assert "net io-ams-disc-pause io-ams-disc-pause.out => halui.program.pause" in wires(webgui)
    assert "net ams-manual-start webgui.ams-manual-start => io-ams.manual.start" in wires(webgui)
    assert "net webgui-io-abort webgui.io-abort => io-abort-or.in1" in wires(webgui)
    assert "net ams-slot-0-sensor => webgui.ams-slot-0-sensor" in wires(webgui)
    assert "net ams-slot-0-mode io-ams.ams-slot-0.mode => webgui.ams-slot-0-mode" in wires(webgui)
    assert "net ams-slot-1-mode io-ams.ams-slot-1.mode => webgui.ams-slot-1-mode" in wires(webgui)


def test_ams_options_and_buffer():
    psf = "\n[analog_input psf]\npin: PC0\n"
    cfg = AMS.replace(
        "enable_pin: !ams:PC3\n",
        "accel: 0\nbuffer: psf\nbuffer_neutral: 0.45\nbuffer_tension: 0.2\nbuffer_speed: 15\nbuffer_limit: 80\nfeed_source: extruder\nfeed_ratio: 1.02\n",
    )
    payload = _payload(PRINTER + IO_BOARD + SENSORS + psf + cfg + SLOT0.replace("sensor_pin: ^ams:PA5\n", "enable_pin: ams:PA1\n"))
    ams = payload["ams"]
    assert ams["accel"] == 0.0
    assert ams["buffer"] == "psf"
    assert ams["feed_source"] == "extruder"
    assert ams["feed_ratio"] == pytest.approx(1.02)
    assert (ams["buffer_neutral"], ams["buffer_tension"], ams["buffer_speed"], ams["buffer_limit"]) == (0.45, 0.2, 15, 80)
    slot = ams["slots"][0]
    assert slot["enable_pin"] == "ams:PA1" and slot.get("sensor_pin") is None

    # Analog input routes to remora.PV.N and generates an "Analog In" firmware module
    fragment = assemble_machine(payload)
    analog_mods = [m.module for m in fragment.firmware_modules if m.module.get("Type") == "Analog In"]
    assert len(analog_mods) == 1
    assert analog_mods[0]["Pin"] == "PC_0"
    assert analog_mods[0]["Comment"] == "psf"

    hal = compile_machine_hal(payload)
    assert "loadrt ams_feed names=ams-feed" in hal
    assert re.search(r"^net psf-in remora\.PV\.\d", hal, re.M)
    assert "net psf-in => ams-feed.buffer" in wires(hal)
    assert "net ams-feed-active ams-feed.active => io-ams.follow.enable" in wires(hal)
    assert "net ams-feed-target ams-feed.target-pos => io-ams.follow.target" in wires(hal)
    assert "net io-follow-motor motion.analog-out-13 => io-ams.follow.motor" in wires(hal)
    assert "net io-follow-enable motion.digital-out-10 => ams-feed.enable" in wires(hal)

    webgui = render_webgui_connections(payload)
    assert "net psf-in => webgui.psf" in wires(webgui)
    assert "net ve-program-running => ams-feed.program-running" in wires(webgui)
    assert "net ams-pause ams-pause-or.out => halui.program.pause" in wires(webgui)


def test_analog_input_on_io_board():
    psf = "\n[analog_input psf]\npin: ams:PC5\n"
    payload = _payload(PRINTER + IO_BOARD + SENSORS + psf + AMS + "buffer: psf\n" + SLOT0)
    hal = compile_machine_hal(payload)
    assert "--analog=pc5=PC_5" in hal
    assert "net psf-in <= io-ams.analog.pc5" in wires(hal)


@pytest.mark.parametrize("cfg, error", [
    (AMS, InvalidValueError),                                            # no slot
    (SLOT0, InvalidValueError),                                          # a slot without [ams]
    (AMS + SLOT1, InvalidValueError),                                    # slots not from 0
    (AMS + SLOT0 + "\n[ams_slot 4]\nstep_pin: ams:PA1\ndir_pin: ams:PA2\n", InvalidValueError),
    (AMS + "\n[ams_slot 0]\nstep_pin: ams:PC2\n", MissingRequiredKeywordError),
    (AMS + SLOT0.replace("ams:PC2", "nope:PC2"), UndefinedMcuError),     # unknown MCU prefix
    (AMS + SLOT0.replace("sensor_pin: ^ams:PA5\n", "rotation_distance: 0\n"), InvalidValueError),
    (AMS.replace("toolhead_filament", "nope") + SLOT0, InvalidValueError),
    (AMS + "buffer: nonexistent\n" + SLOT0, InvalidValueError),
    (AMS + "buffer_neutral: 0.5\nbuffer_tension: 0.51\n" + SLOT0, InvalidValueError),
    (AMS + "buffer_tension: 1.5\n" + SLOT0, InvalidValueError),
    (AMS + "buffer_speed: 0\n" + SLOT0, InvalidValueError),
    (AMS + "buffer_limit: -1\n" + SLOT0, InvalidValueError),
    (AMS + "feed_ratio: 2.0\n" + SLOT0, InvalidValueError),
])
def test_bad_ams_sections(cfg, error):
    with pytest.raises(error):
        _graph(PRINTER + IO_BOARD + SENSORS + cfg)


def test_optional_hardware_enable_output():
    payload = _payload(PRINTER + IO_BOARD + SENSORS + AMS + "enable_output: PB7\n" + SLOT0)
    fragment = assemble_machine(payload)
    routed = [r for r in fragment.requests if r.owner == "ams"]
    assert [(r.signal, r.pin.pin_id) for r in routed] == [("user-enable-out", "PB7")]
    assert any(re.match(r"net user-enable-out .*=> .*remora\.output\.", n) for n in wires(fragment))


def test_the_tool_change_knows_the_nozzle_temperature_and_its_limit():
    from services.machinetemplates.ini_template_generator import render_ini_template

    payload = _payload(PRINTER + IO_BOARD + SENSORS + AMS + SLOT0)
    nozzle = HardwareRecords.nozzle(payload)
    assert nozzle is not None and nozzle.id == "heater_extruder"
    assert "net extruder-PV => motion.analog-in-10" in wires(compile_machine_hal(payload))
    ini = render_ini_template("m", [], ams=HardwareRecords.ams(payload), nozzle=nozzle)
    assert "MIN_EXTRUDE_TEMP = 170" in ini and "NOZZLE_TEMP = 10" in ini
    assert "MIN_EXTRUDE_TEMP" not in render_ini_template("m", [], ams=HardwareRecords.ams(payload))
