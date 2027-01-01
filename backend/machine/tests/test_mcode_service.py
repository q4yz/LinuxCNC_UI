"""Tests for :class:`services.machine.McodeService.McodeService`."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from core.led_color import SetLed
from dtos.tools.HeaterDto import HeaterSettingsDTO
from exceptions.http import BadRequestError
from services.machine.ConsoleLogger import LogLevel
from services.machine.McodeService import McodeService


def _hardware_payload() -> dict[str, Any]:
    return {
        "tools": [
            {"id": "heater_extruder", "type": "extruder", "sensor": "temp_extruder"},
            {"id": "heater_bed", "type": "heated_bed", "sensor": "temp_bed"},
        ],
        "fans": [
            {"id": "fan", "kind": "part", "pin": "PA0"},
            {"id": "heater_placeholder", "kind": "part", "pin": "!PA1"},
            {"id": "hotend_fan", "kind": "heater_fan", "pin": "PA2"},
        ],
        "duplicate_pin_overrides": ["mcu:PA1"],
        "leds": [
            {"id": "sb", "chain_count": 3},
        ],
    }


class _FakeConfig:
    def __init__(self, payload: dict[str, Any] | None = None) -> None:
        self._payload = payload if payload is not None else _hardware_payload()

    def load_payload(self) -> dict[str, Any]:
        return self._payload


class _FakeHeaterService:
    def __init__(self) -> None:
        self.calls: list[HeaterSettingsDTO] = []

    def set_heater(self, settings: HeaterSettingsDTO) -> None:
        self.calls.append(settings)


class _FakeTemperatureService:
    def __init__(self, readings: dict[str, list[float]]) -> None:
        self._readings = {k: list(v) for k, v in readings.items()}

    def get_states(self) -> list[Any]:
        states = []
        for sensor_id, values in self._readings.items():
            val = values.pop(0) if len(values) > 1 else values[0]
            states.append(SimpleNamespace(id=sensor_id, actual_temperature=val))
        return states


class _FakeIoService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, float]] = []

    def set_value(self, pin_id: str, value: float) -> None:
        self.calls.append((pin_id, value))


class _FakeLedService:
    def __init__(self) -> None:
        self.calls: list[SetLed] = []

    def set(self, command: SetLed) -> None:
        self.calls.append(command)


class _FakePrintTuningService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, float]] = []

    def set_flow(self, value: float) -> None:
        self.calls.append(("flow", value))

    def set_z_offset(self, value: float) -> None:
        self.calls.append(("z_offset", value))

    def adjust_z_offset(self, value: float) -> None:
        self.calls.append(("z_adjust", value))

    def set_pressure_advance(self, value: float) -> None:
        self.calls.append(("pressure_advance", value))


class _FakeConsoleLogger:
    def __init__(self) -> None:
        self.events: list[tuple[str, LogLevel, str]] = []

    def log_event(self, message: str, *, level: LogLevel, source: str) -> None:
        self.events.append((message, level, source))


def _make_service(
    *,
    payload: dict[str, Any] | None = None,
    readings: dict[str, list[float]] | None = None,
    poll_interval: float = 0.0,
    timeout_s: float = 5.0,
):
    heaters = _FakeHeaterService()
    temps = _FakeTemperatureService(readings or {"temp_extruder": [25.0], "temp_bed": [25.0]})
    io = _FakeIoService()
    leds = _FakeLedService()
    tuning = _FakePrintTuningService()
    console = _FakeConsoleLogger()
    service = McodeService(
        config=_FakeConfig(payload),
        heater_service=heaters,
        temperature_service=temps,
        io_service=io,
        led_service=leds,
        print_tuning_service=tuning,
        console_logger=console,
        poll_interval=poll_interval,
        timeout_s=timeout_s,
    )
    return service, heaters, io, leds, tuning, console


def _run(coro):
    return asyncio.run(coro)


def test_heater_helper_and_marlin_aliases():
    service, heaters, _, _, _, _ = _make_service()

    res = _run(service.execute("M180", 215, 0, p_given=True))
    assert res == {"status": "ok", "code": "M180", "action": "M180"}
    assert heaters.calls[-1] == HeaterSettingsDTO(id="heater_extruder", target_temperature=215.0)

    _run(service.execute("M180", 60, -1, p_given=True))
    assert heaters.calls[-1] == HeaterSettingsDTO(id="heater_bed", target_temperature=60.0)

    _run(service.execute("M104", 205, -1, p_given=True))
    assert heaters.calls[-1] == HeaterSettingsDTO(id="heater_extruder", target_temperature=205.0)

    _run(service.execute("M140", 55, 0, p_given=True))
    assert heaters.calls[-1] == HeaterSettingsDTO(id="heater_bed", target_temperature=55.0)

    # Zero target on wait codes does not wait.
    _run(service.execute("M109", 0, -1, p_given=True))
    assert heaters.calls[-1] == HeaterSettingsDTO(id="heater_extruder", target_temperature=0.0)

    _run(service.execute("M190", 0, -1, p_given=True))
    assert heaters.calls[-1] == HeaterSettingsDTO(id="heater_bed", target_temperature=0.0)


def test_marlin_heater_code_requires_p_and_logs_console_error():
    service, _, _, _, _, console = _make_service()
    with pytest.raises(BadRequestError, match="needs P"):
        _run(service.execute("M104", -1, -1, p_given=True))
    assert len(console.events) == 1
    assert "M104 failed:" in console.events[0][0]
    assert console.events[0][1] == LogLevel.ERROR


def test_unknown_heater_raises_and_logs():
    service, _, _, _, _, console = _make_service()
    with pytest.raises(BadRequestError, match="no extruder 3"):
        _run(service.execute("M109", 200, 3, p_given=True))
    assert "M109 failed:" in console.events[-1][0]
    assert "no extruder 3" in console.events[-1][0]


def test_part_fan_and_marlin_fan_aliases():
    service, _, io, _, _, _ = _make_service()

    _run(service.execute("M182", 255, 0, p_given=True))
    assert io.calls[-1] == ("fan", 100.0)

    _run(service.execute("M106", 128, -1, p_given=True))
    assert io.calls[-1] == ("fan", pytest.approx(128 / 255 * 100.0))

    # M106 without P -> full speed
    _run(service.execute("M106", -1, -1, p_given=True))
    assert io.calls[-1] == ("fan", 100.0)

    _run(service.execute("M107", -1, -1, p_given=False))
    assert io.calls[-1] == ("fan", 0.0)

    # Placeholder fan (duplicate pin) and heater_fan are excluded.
    with pytest.raises(BadRequestError, match="no part fan 1"):
        _run(service.execute("M182", 255, 1, p_given=True))


def test_led_m183():
    service, _, _, leds, _, _ = _make_service()

    _run(service.execute("M183", float(0xFF8000), 2, p_given=True))
    assert leds.calls[-1] == SetLed(led="sb", red=1.0, green=128 / 255, blue=0.0, index=2)

    _run(service.execute("M183", float(0x00FF00), 0, p_given=True))
    assert leds.calls[-1] == SetLed(led="sb", red=0.0, green=1.0, blue=0.0, index=None)

    with pytest.raises(BadRequestError, match="no LED chain 2"):
        _run(service.execute("M183", 0, 200, p_given=True))


def test_print_tuning_m184_m185_m186():
    service, _, _, _, tuning, _ = _make_service()

    _run(service.execute("M184", 95.0, -1, p_given=True))
    _run(service.execute("M185", 0.1, 0, p_given=True))
    _run(service.execute("M185", -0.02, 1, p_given=True))
    _run(service.execute("M185", 0.2, -1, p_given=True))
    _run(service.execute("M186", 0.05, -1, p_given=True))

    assert tuning.calls == [
        ("flow", 95.0),
        ("z_offset", 0.1),
        ("z_adjust", -0.02),
        ("z_offset", 0.2),
        ("pressure_advance", 0.05),
    ]


def test_m109_waits_until_within_tolerance():
    service, heaters, _, _, _, _ = _make_service(
        readings={"temp_extruder": [180.0, 195.0, 198.5]},
        poll_interval=0.0,
    )
    res = _run(service.execute("M109", 200.0, -1, p_given=True))
    assert res == {"status": "ok", "code": "M109", "action": "M181"}
    assert heaters.calls[-1] == HeaterSettingsDTO(id="heater_extruder", target_temperature=200.0)


def test_m190_timeout_raises_and_logs():
    service, _, _, _, _, console = _make_service(
        readings={"temp_bed": [30.0]},
        poll_interval=0.01,
        timeout_s=0.02,
    )
    with pytest.raises(BadRequestError, match="did not reach 60 C"):
        _run(service.execute("M190", 60.0, -1, p_given=True))
    assert "M190 failed:" in console.events[-1][0]


def test_m109_aborts_cleanly_on_client_disconnect():
    service, _, _, _, _, console = _make_service(
        readings={"temp_extruder": [50.0]},
        poll_interval=0.0,
        timeout_s=60.0,
    )

    async def disconnected() -> bool:
        return True

    res = _run(service.execute("M109", 210.0, 0, p_given=True, is_disconnected=disconnected))
    assert res["status"] == "ok"
    assert console.events == []


def test_m187_records_the_loaded_ams_slot():
    recorded: list[int] = []
    service = McodeService(ams_service=SimpleNamespace(record_current=recorded.append))
    for slot in (-2.0, 1.0, -1.0):
        assert _run(service.execute("M187", slot, -1.0, p_given=True))["action"] == "M187"
    assert recorded == [-2, 1, -1]
