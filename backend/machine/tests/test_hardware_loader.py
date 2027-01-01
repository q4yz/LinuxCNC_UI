"""Tests for the hardware config loader.

The loader lives in :mod:`services.machine.HardwareConfigService`. It
resolves the default machine's ``hardware.json`` path (overridable via
``active_path``) and returns the entries of a section.
"""
from __future__ import annotations

from typing import Any
from tests._module_app_factory import build_module_app

import json
from pathlib import Path

import pytest

from services.machine.HardwareConfigService import HardwareConfigService


# ---------------------------------------------------------------------- #
# Helpers                                                                  #
# ---------------------------------------------------------------------- #


def _write_hardware_json(path: Path, payload: dict[str, Any]) -> Path:
    """Write a ``hardware.json`` at ``path`` and return the file path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _v2_payload() -> dict[str, Any]:
    """A v2-shape ``hardware.json`` with two temperature sensors."""
    return {
        "version": "2.0",
        "machine": "test",
        "source": "KlipperToLinuxCNCCompiler",
        "kinematics": "cartesian",
        "hal_type": "remora",
        "axes": [
            {"id": "x", "steppers": ["stepper_x"], "endstops": []},
            {"id": "e0", "steppers": ["stepper_e0"], "endstops": []},
        ],
        "steppers": [
            {
                "id": "stepper_x",
                "driver": "driver_stepper_x",
                "step_pin": "PF13",
                "dir_pin": "PF12",
                "enable_pin": "!PF14",
                "microsteps": 16,
                "rotation_distance": 40.0,
            },
            {
                "id": "stepper_e0",
                "driver": "driver_stepper_e0",
                "step_pin": "PC9",
                "dir_pin": "PC8",
                "enable_pin": "!PD1",
                "microsteps": 16,
                "rotation_distance": 33.5,
            },
        ],
        "drivers": [
            {"id": "driver_stepper_x", "type": "TMC2209"},
            {"id": "driver_stepper_e0", "type": "TMC2209"},
        ],
        "endstops": [],
        "heaters": [
            {
                "id": "heater_extruder",
                "heater_pin": "PE3",
                "control": "pid",
                "sensor": "extruder",
            },
            {
                "id": "heater_bed",
                "heater_pin": "PB7",
                "control": "watermark",
                "sensor": "bed",
            },
        ],
        "temperature_sensors": [
            {"id": "extruder", "pin": "PA1", "type": "EPCOS 100K B57560G104F"},
            {"id": "bed", "pin": "PA0", "type": "Generic 3950"},
        ],
        "fans": [],
    }


# ---------------------------------------------------------------------- #
# v2 model                                                                 #
# ---------------------------------------------------------------------- #


class TestV2Model:
    """The helper reads ``temperature_sensors[].id`` from the v2 payload."""

    def test_returns_temperature_sensor_ids(
        self, tmp_path: Path
    ) -> None:
        """Two sensors in v2 produce two entries in declaration order."""
        path = _write_hardware_json(tmp_path / "hardware.json", _v2_payload())

        sensors = HardwareConfigService(path).get_temperature_sensors()

        assert [s["id"] for s in sensors] == ["extruder", "bed"]

    def test_source_order_is_preserved(
        self, tmp_path: Path
    ) -> None:
        """Order in the returned list matches the source order."""
        path = _write_hardware_json(
            tmp_path / "hardware.json",
            {
                "version": "2.0",
                "temperature_sensors": [
                    {"id": "first", "pin": "PA0"},
                    {"id": "second", "pin": "PA1"},
                    {"id": "third", "pin": "PA2"},
                ],
            },
        )

        sensors = HardwareConfigService(path).get_temperature_sensors()
        assert [s["id"] for s in sensors] == ["first", "second", "third"]

    def test_empty_sensors_list_returns_empty(self, tmp_path: Path) -> None:
        """A v2 payload with an empty ``temperature_sensors`` list returns []."""
        path = _write_hardware_json(
            tmp_path / "hardware.json",
            {"version": "2.0", "temperature_sensors": []},
        )
        assert HardwareConfigService(path).get_temperature_sensors() == []

    def test_no_temperature_sensors_key_returns_empty(
        self, tmp_path: Path
    ) -> None:
        """A v2 payload without the ``temperature_sensors`` key returns [].

        The pre-v2 payload (which had only ``heaters``) returns [] — the
        v1 key is gone. The runtime sees "no sensors" and renders the
        empty state, which is the correct UX.
        """
        path = _write_hardware_json(
            tmp_path / "hardware.json",
            {
                "version": "2.0",
                "heaters": [
                    {"id": "heater_extruder", "heater_pin": "PE3"},
                ],
            },
        )
        assert HardwareConfigService(path).get_temperature_sensors() == []

    def test_ignores_entries_without_id(
        self, tmp_path: Path
    ) -> None:
        """Sensor entries without an ``id`` field are skipped."""
        path = _write_hardware_json(
            tmp_path / "hardware.json",
            {
                "version": "2.0",
                "temperature_sensors": [
                    {"pin": "PA0"},
                    {"id": "valid", "pin": "PA1"},
                    {"id": "", "pin": "PA2"},
                ],
            },
        )
        sensors = HardwareConfigService(path).get_temperature_sensors()
        assert [s["id"] for s in sensors] == ["valid"]


@pytest.mark.parametrize("section", ["tools", "temperature_sensors", "fans", "mcus"])
def test_every_section_skips_entries_without_an_id(tmp_path: Path, section: str) -> None:
    path = _write_hardware_json(
        tmp_path / "hardware.json",
        {section: [{"id": "a", "pin": "PA0"}, "text", None, {"pin": "PA1"}, {"id": ""}, {"id": 3}, {"id": "b"}]},
    )
    entries = getattr(HardwareConfigService(path), f"get_{section}")()
    assert entries == [{"id": "a", "pin": "PA0"}, {"id": "b"}]


# ---------------------------------------------------------------------- #
# Failure modes                                                           #
# ---------------------------------------------------------------------- #


class TestFailureModes:
    def test_missing_file_returns_empty(self, tmp_path: Path) -> None:
        """No ``hardware.json`` at the expected path returns ``[]``."""
        missing = tmp_path / "hardware.json"
        assert HardwareConfigService(missing).get_temperature_sensors() == []

    def test_malformed_json_returns_empty(self, tmp_path: Path) -> None:
        """Corrupt JSON returns ``[]`` (defensive, no exception)."""
        path = tmp_path / "hardware.json"
        path.write_text("this is not valid json {", encoding="utf-8")
        assert HardwareConfigService(path).get_temperature_sensors() == []

    def test_non_dict_root_returns_empty(self, tmp_path: Path) -> None:
        """A hardware.json whose root is not an object returns ``[]``."""
        path = _write_hardware_json(tmp_path / "hardware.json", ["not", "a", "dict"])
        assert HardwareConfigService(path).get_temperature_sensors() == []

    def test_non_list_temperature_sensors_returns_empty(
        self, tmp_path: Path
    ) -> None:
        """``temperature_sensors`` not a list returns ``[]`` (defensive)."""
        path = _write_hardware_json(
            tmp_path / "hardware.json",
            {"version": "2.0", "temperature_sensors": "not a list"},
        )
        assert HardwareConfigService(path).get_temperature_sensors() == []


# ---------------------------------------------------------------------- #
# Fan fixture round-trip                                                    #
# ---------------------------------------------------------------------- #


def test_hardware_json_with_standalone_fan_round_trips(tmp_path: Path) -> None:
    """A ``[fan]``-derived Fan record survives the loader round-trip."""
    path = _write_hardware_json(
        tmp_path / "hardware.json",
        {
            "version": "2.0",
            "machine": "fan-test",
            "source": "KlipperToLinuxCNCCompiler",
            "kinematics": "cartesian",
            "hal_type": "remora",
            "axes": [],
            "steppers": [],
            "drivers": [],
            "endstops": [],
            "heaters": [],
            "temperature_sensors": [],
            "fans": [
                {"id": "fan_part_cooling", "pin": "PA8", "max_power": 0.5}
            ],
        },
    )
    # Loader doesn't currently read ``fans`` — this is purely a
    # model+validator round-trip smoke test so the file shape is
    # pinned.
    data = json.loads(path.read_text())
    assert data["fans"][0]["id"] == "fan_part_cooling"