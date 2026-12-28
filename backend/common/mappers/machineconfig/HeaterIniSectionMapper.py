"""A heater/extruder tool's id -> its `machine.ini` PID section name."""

from __future__ import annotations


# @intent:INT-0175 A heater/extruder tool's id -> its machine.ini PID section name
def heater_ini_section(heater_id: str) -> str:
    """`"heater_bed"` -> `"HEATER_BED"`."""
    return heater_id.upper()


__all__ = ["heater_ini_section"]
