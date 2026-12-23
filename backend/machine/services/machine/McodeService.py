"""User M-code execution service (``POST /api/v1/mcode``).

Centralises the Marlin / helper user M-codes (``M104``, ``M106``, ``M107``,
``M109``, ``M140``, ``M180``–``M187``, ``M190``) inside the machine backend
so the executables in ``machine_config/m_codes/`` are thin forwarders rather
than duplicating hardware.json parsing, HAL polling, and endpoint routing.

Supported codes:

* ``M104 P<°C> [Q<extruder>]``   hotend target (``M180``)
* ``M109 P<°C> [Q<extruder>]``   hotend target, wait (``M181``)
* ``M140 P<°C>``                 bed target (``M180 Q-1``)
* ``M190 P<°C>``                 bed target, wait (``M181 Q-1``)
* ``M106 [P<0-255>] [Q<fan>]``   part fan, no P = full speed (``M182``)
* ``M107 [Q<fan>]``              part fan off (``M182 P0``)
* ``M180 P<°C> Q<heater>``       set a heater's target
* ``M181 P<°C> Q<heater>``       set a heater's target and wait until reached
* ``M182 P<0-255> Q<fan>``       set a part fan's speed
* ``M183 P<0xRRGGBB> Q<chain*100+LED>``  set an LED chain/index colour
* ``M184 P<%>``                  flow rate (``M221 S<%>``)
* ``M185 P<mm> Q<0|1>``          live Z offset (Q0 set, Q1 adjust)
* ``M186 P<k>``                  pressure advance (``M900 K``)
* ``M187 P<slot>``               the AMS slot loaded now (-1 none, -2 unknown), from ``ams_*.ngc``
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Awaitable, Callable, Optional

from core.filament_contract import RECORD_CODE
from core.led_color import SetLed
from dtos.tools.HeaterDto import HeaterSettingsDTO
from exceptions.http import BadRequestError, ConflictError, NotFoundError
from services.io.IoService import get_io_service
from services.io.LedService import get_led_service
from services.machine.ConsoleLogger import LogLevel, get_console_logger
from services.machine.HardwareConfigService import HardwareConfigService
from services.program.PrintTuningService import get_print_tuning_service
from services.temperature.HeaterService import get_heater_service
from services.temperature.TemperatureService import get_temperature_service

TOLERANCE_C = 2.0
TIMEOUT_S = 1800.0
POLL_INTERVAL_S = 0.5

#: Marlin code -> (helper action code, fixed Q or None to use caller's Q).
MARLIN_ALIASES: dict[str, tuple[str, Optional[int]]] = {
    "M104": ("M180", None),
    "M109": ("M181", None),
    "M140": ("M180", -1),
    "M190": ("M181", -1),
    "M106": ("M182", None),
    "M107": ("M182", None),
}


# @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
def _qualified(pin: Any) -> str:
    text = str(pin or "").lstrip("!^~")
    return text if ":" in text else "mcu:" + text


# @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
def _part_fans(payload: dict[str, Any]) -> list[str]:
    # A heater's placeholder fan shares the heater's pin: never a target.
    shared = set(payload.get("duplicate_pin_overrides") or [])
    return [
        str(f["id"])
        for f in payload.get("fans") or []
        if isinstance(f, dict)
        and f.get("id")
        and f.get("kind", "part") == "part"
        and _qualified(f.get("pin")) not in shared
    ]


# @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
def _resolve_heater(payload: dict[str, Any], index: int) -> tuple[str, str]:
    tools = [t for t in payload.get("tools") or [] if isinstance(t, dict)]
    if index < 0:
        found = [t for t in tools if t.get("type") == "heated_bed"]
        what = "heated bed"
        index = 0
    else:
        found = [t for t in tools if t.get("type") == "extruder"]
        what = f"extruder {index}"
    if index >= len(found):
        raise BadRequestError(f"this machine has no {what}")
    return str(found[index]["id"]), str(found[index].get("sensor") or "")


# @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
def _read_actual_temperature(temperature_service: Any, tool_id: str, sensor_id: str) -> float:
    states = temperature_service.get_states()
    by_id = {s.id: s for s in states}
    state = by_id.get(sensor_id) if sensor_id else None
    if state is None:
        state = by_id.get(tool_id)
    if state is None or state.actual_temperature is None:
        raise BadRequestError(f"cannot read temperature for {sensor_id or tool_id}")
    return float(state.actual_temperature)


class McodeService:
    """Executes user M-codes directly against the machine backend services."""

    def __init__(
        self,
        *,
        config: Optional[HardwareConfigService] = None,
        heater_service: Any = None,
        temperature_service: Any = None,
        io_service: Any = None,
        led_service: Any = None,
        print_tuning_service: Any = None,
        ams_service: Any = None,
        console_logger: Any = None,
        poll_interval: float = POLL_INTERVAL_S,
        timeout_s: float = TIMEOUT_S,
    ) -> None:
        self._config = config
        self._heater_service = heater_service
        self._temperature_service = temperature_service
        self._io_service = io_service
        self._led_service = led_service
        self._print_tuning_service = print_tuning_service
        self._ams_service = ams_service
        self._console_logger = console_logger
        self._poll_interval = poll_interval
        self._timeout_s = timeout_s

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    def _hardware(self) -> dict[str, Any]:
        return (self._config or HardwareConfigService()).load_payload()

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    def _log_error(self, code: str, message: str) -> None:
        logger = self._console_logger or get_console_logger()
        logger.log_event(
            f"{code[:16] or 'M-code'} failed: {message.strip()[:500]} - LinuxCNC stops the program.",
            level=LogLevel.ERROR,
            source="CMD",
        )

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    async def execute(
        self,
        code: str,
        p: float = 0.0,
        q: float = 0.0,
        *,
        p_given: Optional[bool] = None,
        is_disconnected: Optional[Callable[[], Awaitable[bool]]] = None,
    ) -> dict[str, Any]:
        orig_code = code.strip().upper()
        try:
            action = await self._dispatch(orig_code, p, q, p_given=p_given, is_disconnected=is_disconnected)
        except (BadRequestError, ConflictError, NotFoundError, ValueError) as exc:
            message = getattr(exc, "detail", None) or str(exc)
            self._log_error(orig_code, message)
            if isinstance(exc, BadRequestError):
                raise
            raise BadRequestError(message) from exc
        return {"status": "ok", "code": orig_code, "action": action}

    # @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
    async def _dispatch(
        self,
        orig_code: str,
        p: float,
        q: float,
        *,
        p_given: Optional[bool],
        is_disconnected: Optional[Callable[[], Awaitable[bool]]],
    ) -> str:
        p_val = float(p)
        q_int = int(round(float(q)))
        action = orig_code

        if orig_code in MARLIN_ALIASES:
            # LinuxCNC passes -1 for a P / Q word the G-code line omitted.
            has_p = (p_val >= 0) if p_given is None else (p_given and p_val >= 0)
            action, fixed_q = MARLIN_ALIASES[orig_code]
            if fixed_q is not None:
                q_int = fixed_q
            elif q_int < 0:
                q_int = 0
            if orig_code == "M107":
                p_val = 0.0
            elif orig_code == "M106" and not has_p:
                p_val = 255.0  # Marlin: M106 without S is full speed
            elif not has_p:
                raise BadRequestError(f"{orig_code} needs P<°C> (S in Marlin)")

        if action in ("M184", "M185", "M186"):
            tuning = self._print_tuning_service or get_print_tuning_service()
            if action == "M184":
                tuning.set_flow(p_val)
            elif action == "M186":
                tuning.set_pressure_advance(p_val)
            elif q_int == 1:
                tuning.adjust_z_offset(p_val)
            else:
                tuning.set_z_offset(p_val)
            return action

        if action == RECORD_CODE:
            from services.filament.AmsService import get_ams_service

            (self._ams_service or get_ams_service()).record_current(int(round(p_val)))
            return action

        payload = self._hardware()

        if action == "M183":
            leds = [l for l in payload.get("leds") or [] if isinstance(l, dict)]
            chain, index = divmod(q_int, 100)
            if not 0 <= chain < len(leds):
                raise BadRequestError(f"this machine has no LED chain {chain}")
            color = max(0, min(0xFFFFFF, int(round(p_val))))
            cmd = SetLed(
                led=str(leds[chain]["id"]),
                red=(color >> 16 & 255) / 255.0,
                green=(color >> 8 & 255) / 255.0,
                blue=(color & 255) / 255.0,
                index=index or None,
            )
            (self._led_service or get_led_service()).set(cmd)
            return action

        if action == "M182":
            fans = _part_fans(payload)
            if not 0 <= q_int < len(fans):
                raise BadRequestError(f"this machine has no part fan {q_int}")
            percent = max(0.0, min(255.0, p_val)) / 255.0 * 100.0
            (self._io_service or get_io_service()).set_value(fans[q_int], percent)
            return action

        if action not in ("M180", "M181"):
            raise BadRequestError("run as M104, M106, M107, M109, M140, M180-M187, or M190")

        tool_id, sensor_id = _resolve_heater(payload, q_int)
        target = max(0.0, p_val)
        (self._heater_service or get_heater_service()).set_heater(
            HeaterSettingsDTO(id=tool_id, target_temperature=target)
        )

        if action == "M181" and target > 0 and sensor_id:
            temp_service = self._temperature_service or get_temperature_service()
            deadline = time.monotonic() + self._timeout_s
            while _read_actual_temperature(temp_service, tool_id, sensor_id) < target - TOLERANCE_C:
                if is_disconnected is not None and await is_disconnected():
                    return action
                if time.monotonic() > deadline:
                    raise BadRequestError(f"{tool_id} did not reach {target:.0f} C in {int(self._timeout_s)} s")
                await asyncio.sleep(self._poll_interval)

        return action


_mcode_service: Optional[McodeService] = None


# @intent:INT-0063 State, mode, MDI and M-code commands go through service facades over the NML channels
def get_mcode_service() -> McodeService:
    global _mcode_service
    if _mcode_service is None:
        _mcode_service = McodeService()
    return _mcode_service


__all__ = ["MARLIN_ALIASES", "McodeService", "TIMEOUT_S", "TOLERANCE_C", "get_mcode_service"]
