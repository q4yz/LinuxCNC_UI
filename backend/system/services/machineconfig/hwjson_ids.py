"""ID derivation helpers and float formatting for ``hardware.json`` v2."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .parser.naming import derive_heater_sensor_id

if TYPE_CHECKING:
    from models.machineconfig import MachineConfigGraph


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _stepper_id(section_name: str) -> str:
    """Canonical id for a stepper entry.

    Derived from the Klipper section name. ``[stepper_x]`` ->
    ``stepper_x``; ``[stepper_x1]`` -> ``stepper_x1``; named
    extruders ``[extruder hotend]`` use the heater id so the
    cross-reference from the heater to its stepper is implicit.
    """
    return section_name


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _driver_id(graph: MachineConfigGraph | None, stepper_section: str) -> str:
    """Canonical id for a driver entry.

    The driver id is ``driver_<stepper_id>`` so a one-to-one
    relationship holds by default. Profiles with shared drivers
    (rare) can override later via a separate id policy.
    """
    return f"driver_{stepper_section}"


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _endstop_id(endstop_section: str) -> str:
    """Canonical id for an endstop record.

    One record per Klipper ``[endstop_switch NAME]`` section; the id
    is ``endstop_<NAME>``. Axes reference this id via
    ``Axis.endstop`` so the runtime can find the pin. The id is
    lower-cased to match the canonical ``^[a-z][a-z0-9_]*$``
    pattern enforced by the hardware.json v2 model.
    """
    return f"endstop_{endstop_section.lower()}"


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _heater_id(heater_section: str) -> str:
    """Canonical id for a heater entry.

    ``[heater_bed]`` -> ``heater_bed``; ``[heater_generic chamber]``
    -> ``heater_generic_chamber``; ``[extruder]`` -> ``heater_extruder``
    so the canonical id is uniform across all heater shapes.
    """
    if heater_section == "extruder":
        return "heater_extruder"
    if heater_section.startswith("heater_"):
        return heater_section
    return f"heater_{heater_section}"


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _temperature_sensor_id(heater_section: str) -> str:
    """Canonical id for a temperature sensor.

    Temperature sensors today are auto-discovered from the
    ``heater_pin``/``sensor_pin`` fields of heater-shaped sections,
    so the id matches the heater's id (minus the ``heater_`` prefix
    to keep the type-agnostic ``id`` namespace uniform across the
    heater, sensor, and fan derived from the same source section).
    """
    return derive_heater_sensor_id(heater_section)


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _fan_id(heater_section: str) -> str:
    """Canonical id for a fan entry.

    Driven by the ``fan`` field on a heater; the id is the
    ``fan_<heater_section>`` convention so the same fan is
    addressable by the same handle whether it's referenced from a
    heater or a future standalone controller.
    """
    if heater_section == "extruder":
        return "fan_extruder"
    if heater_section.startswith("heater_"):
        return f"fan_{heater_section}"
    return f"fan_heater_{heater_section}"


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _fmt_float(value: float | None) -> float | None:
    """Format a float, returning None for missing values."""
    if value is None:
        return None
    return round(float(value), 4)
