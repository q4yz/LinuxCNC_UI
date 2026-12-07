"""Heaters off when the machine leaves ON — and they stay off.

E-stop, power off, a fault that drops the machine out of ON (a joint
following error, the CAN status bit, ...): every heater target goes to 0.
The HAL loops already stop heating while the machine is off (each heater's
``heat-ok`` gate), but the target stayed — so powering back on resumed
heating on its own, unattended. Now nothing heats again until someone sets
a target (the UI, M104 / M140 of the next print). No automatic recovery.

The heater faults themselves are realtime: each heater's ``heater``
component (generated HAL) cuts its output and E-stops the machine on a
temperature outside min_temp ... max_temp or a thermal runaway. Its message
only reaches LinuxCNC's log, so this service also reads every heater's
``heater-<id>.fault-code`` and says in the console which heater and why.

Fed from the servo telemetry loop (10 Hz, runs with or without a browser).
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Optional

from hardware import linuxcnc
from services.machine.ConsoleLogger import LogLevel, get_console_logger
from services.temperature.HeaterService import HeaterService, get_heater_service

logger = logging.getLogger("backend.heater_safety")


#: ``heater.comp``'s ``fault-code``.
FAULTS = {
    1: "below min_temp — the thermistor is open or disconnected",
    2: "above max_temp — a shorted thermistor or an overheating heater",
    3: "no temperature reading",
    4: "thermal runaway — the temperature fell away from the target (thermistor or heater out of its block, "
       "a draught)",
    5: "not heating at the expected rate — check the heater, its wiring and fuse",
}


class HeaterSafetyService:
    def __init__(self, heaters: Optional[HeaterService] = None,
                 read_pin: Optional[Callable[[str], Any]] = None,
                 heater_ids: Optional[List[str]] = None) -> None:
        self._heaters = heaters
        self._was_on: Optional[bool] = None
        self._read_pin = read_pin
        self._heater_ids = heater_ids
        self._codes: Dict[str, int] = {}

    # @intent:INT-0071 Heater targets go to zero when the machine leaves ON and stay there
    def guarded_heaters(self) -> List[str]:
        """The heaters with a ``heater`` component (a sensor), from the profile."""
        if self._heater_ids is None:
            try:
                from services.machine.HardwareConfigService import HardwareConfigService

                tools = HardwareConfigService().load_payload().get("tools") or []
                self._heater_ids = [str(t["id"]) for t in tools if isinstance(t, dict)
                                    and t.get("type") in ("extruder", "heated_bed") and t.get("sensor")]
            except Exception:  # noqa: BLE001 - no machine yet: try again later
                return []
        return self._heater_ids

    # @intent:INT-0071 Heater targets go to zero when the machine leaves ON and stay there
    def check_faults(self) -> List[str]:
        """Each heater's ``fault-code``: a new fault is logged once (the
        realtime component has already cut the heater and E-stopped);
        returns the messages logged now."""
        read: Callable[[str], Any]
        if self._read_pin is not None:
            read = self._read_pin
        else:
            from hardware.Connection import read_hal_pin

            read = read_hal_pin
        logged = []
        for heater_id in self.guarded_heaters():
            try:
                raw = read(f"heater-{heater_id}.fault-code")
                code = int(raw) if raw is not None else 0
            except (TypeError, ValueError):
                code = 0
            if code and code != self._codes.get(heater_id, 0):
                message = (f"Heater {heater_id}: {FAULTS.get(code, f'fault {code}')}. The heater is off and the "
                           "machine is in E-stop.")
                get_console_logger().log_event(message, level=LogLevel.ERROR, source="SAFETY")
                logged.append(message)
            self._codes[heater_id] = code
        return logged

    # @intent:INT-0071 Heater targets go to zero when the machine leaves ON and stay there
    def observe(self, task_state: int) -> list[str]:
        """The machine's ``task_state``, every telemetry tick. On the step
        from ON to anything else: every heater target to 0; returns the ids
        of the heaters that had one (empty otherwise)."""
        try:
            self.check_faults()
        except Exception:  # noqa: BLE001 - the realtime side acts regardless
            logger.debug("heater fault check failed", exc_info=True)
        on = task_state == getattr(linuxcnc, "STATE_ON", 4)
        left_on = self._was_on is True and not on
        self._was_on = on
        if not left_on:
            return []
        heaters = self._heaters or get_heater_service()
        try:
            turned_off = heaters.all_off()
        except Exception:  # noqa: BLE001 - logged; the next drop tries again
            logger.exception("Could not turn the heaters off")
            return []
        if turned_off:
            get_console_logger().log_event(
                f"Machine is off: heaters turned off ({', '.join(turned_off)}). "
                "Set the temperatures again after power on.",
                level=LogLevel.WARNING,
                source="SAFETY",
            )
        return turned_off


_service: Optional[HeaterSafetyService] = None


# @intent:INT-0071 Heater targets go to zero when the machine leaves ON and stay there
def get_heater_safety_service() -> HeaterSafetyService:
    global _service
    if _service is None:
        _service = HeaterSafetyService()
    return _service


__all__ = ["FAULTS", "HeaterSafetyService", "get_heater_safety_service"]
