"""[ams] / [ams_slot <n>] (a Remora AMS node): parsing, hardware.json,
and the same tool change outputs as [ace] (INI, HAL)."""
from __future__ import annotations

from pathlib import Path

import pytest
from MachineConfigParser import (
    InvalidValueError,
    MachineConfigParser,
    MissingRequiredKeywordError,
)
from models.machineconfig.HardwareRecords import HardwareRecords
from services.halcompiler import render_webgui_connections
from services.machineconfig.hardware_json_generator import build_hardware_json

PRINTER = Path("tests/fixtures/profiles/full_klipper.cfg").read_text()
SENSORS = "\n[input_pin toolhead_filament]\npin: ^PG11\n"
AMS = "\n[ams]\ntoolhead_sensor: toolhead_filament\nbowden_length: 700\nenable_pin: !PC3\n"
SLOT0 = "\n[ams_slot 0]\nstep_pin: PC2\ndir_pin: PB9\nsensor_pin: ^PA5\n"
SLOT1 = "\n[ams_slot 1]\nstep_pin: PB8\ndir_pin: !PB_7\nsensor_pin: ^PA6\nrotation_distance: 25\nmicrosteps: 8\n"


def _graph(cfg: str):
    return MachineConfigParser().parse_string(cfg)


def _payload(cfg: str):
    return build_hardware_json(_graph(cfg), "m")


def test_ams_reaches_hardware_json():
    payload = _payload(PRINTER + SENSORS + AMS + SLOT1 + SLOT0)
    ace = payload["ace"]
    assert ace["serial"] == "/dev/ttyUSB0" and ace["bowden_length"] == 700.0 and ace["unload_length"] == 750.0
    ams = ace["ams"]
    assert ams["baud"] == 115200 and ams["accel"] == 500.0
    assert [s["index"] for s in ams["slots"]] == [0, 1]                    # sorted
    assert ams["slots"][0] == {"index": 0, "step_pin": "PC_2", "dir_pin": "PB_9", "enable_pin": "!PC_3",
                               "sensor_pin": "^PA_5", "steps_per_mm": pytest.approx(200 * 16 / 22)}
    assert ams["slots"][1]["dir_pin"] == "!PB_7" and ams["slots"][1]["steps_per_mm"] == pytest.approx(64.0)
    record = HardwareRecords.ace(payload)
    assert record is not None and record.slot_count == 2 and record.ams is not None
    # the hand-over pins as for an ACE
    assert "webgui.ace-request" in render_webgui_connections(payload)
    # an [ace] machine has no AMS part
    assert HardwareRecords.ace(_payload(PRINTER + SENSORS + "\n[ace]\ntoolhead_sensor: toolhead_filament\n")).ams is None


def test_ams_options():
    cfg = AMS.replace("enable_pin: !PC3\n", "serial: /dev/serial/by-id/usb-ams\nbaud: 250000\naccel: 0\n")
    ace = _payload(PRINTER + SENSORS + cfg + SLOT0.replace("sensor_pin: ^PA5\n", "enable_pin: PA1\n"))["ace"]
    assert ace["serial"] == "/dev/serial/by-id/usb-ams" and ace["ams"]["baud"] == 250000
    slot = ace["ams"]["slots"][0]
    assert slot["enable_pin"] == "PA_1" and slot.get("sensor_pin") is None


@pytest.mark.parametrize("cfg, error", [
    (AMS, InvalidValueError),                                            # no slot
    (SLOT0, InvalidValueError),                                          # a slot without [ams]
    (AMS + SLOT1, InvalidValueError),                                    # slots not from 0
    (AMS + SLOT0 + "\n[ams_slot 4]\nstep_pin: PA1\ndir_pin: PA2\n", InvalidValueError),
    (AMS + "\n[ams_slot 0]\nstep_pin: PC2\n", MissingRequiredKeywordError),
    (AMS + SLOT0.replace("PC2", "PZ2"), InvalidValueError),              # no such port
    (AMS + SLOT0.replace("PC2", "PC16"), InvalidValueError),
    (AMS + SLOT0.replace("PC2", "!PC2"), InvalidValueError),             # an inverted step pin
    (AMS + SLOT0.replace("^PA5", "^~PA5"), InvalidValueError),
    (AMS + SLOT0.replace("PB9", "PC2"), InvalidValueError),              # step = dir
    (AMS + SLOT0.replace("^PA5", "PC3"), InvalidValueError),             # sensor on the enable pin
    (AMS + SLOT0 + SLOT1.replace("PB8", "PC2"), InvalidValueError),      # a step pin twice
    (AMS + SLOT0.replace("sensor_pin: ^PA5\n", "microsteps: 256\n"), InvalidValueError),   # too many steps/s
    (AMS + SLOT0.replace("sensor_pin: ^PA5\n", "rotation_distance: 0\n"), InvalidValueError),
    (AMS.replace("toolhead_filament", "nope") + SLOT0, InvalidValueError),
    (AMS + SLOT0 + "\n[ace]\ntoolhead_sensor: toolhead_filament\n", InvalidValueError),   # both
    (AMS + "baud: 0\n" + SLOT0, InvalidValueError),
])
def test_bad_ams_sections(cfg, error):
    with pytest.raises(error):
        _graph(PRINTER + SENSORS + cfg)
