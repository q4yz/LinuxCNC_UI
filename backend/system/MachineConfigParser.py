"""Strict parser that builds a linked machine-configuration object graph.

This module is a thin backwards-compatible facade over
:mod:`services.machineconfig.parser`.
"""

from __future__ import annotations

import importlib
from typing import Any


def __getattr__(name: str) -> Any:
    """Resolve re-exports during circular import from ``services.machineconfig``."""
    parser_pkg = importlib.import_module("services.machineconfig.parser")
    if hasattr(parser_pkg, name):
        return getattr(parser_pkg, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


from services.machineconfig.parser import (  # noqa: E402
    ConfigValidationError,
    DuplicateFanError,
    DuplicateHeaterError,
    DuplicateMcuSectionError,
    DuplicateSpindleError,
    DuplicateStepperPinError,
    DuplicateTemperatureSensorError,
    HOST_ADXL_RATES,
    InvalidConnectionError,
    InvalidValueError,
    KlipperConfigParser,
    MachineConfigParser,
    MalformedConfigError,
    MissingEstopSectionError,
    MissingRequiredKeywordError,
    MultipleExtrudersError,
    NODE_ADXL_RATES,
    UndefinedKeywordError,
    UndefinedMcuError,
    UnknownStepperError,
    UnsupportedSectionError,
    _drop_indented_comments,
    _find_section_name_for_mcu,
    _option_present,
    _option_stripped,
    _wrap_configparser_error,
    chip_for_board,
    derive_axis_letter,
    derive_fan_name,
    derive_heater_name,
    derive_heater_sensor_id,
    derive_spindle_name,
    logger,
    parse_config,
    split_pin,
)

# Remove bootstrap hook once all re-exports are bound in module globals.
del __getattr__

__all__ = [
    "ConfigValidationError",
    "DuplicateFanError",
    "DuplicateHeaterError",
    "DuplicateMcuSectionError",
    "DuplicateSpindleError",
    "DuplicateStepperPinError",
    "DuplicateTemperatureSensorError",
    "InvalidConnectionError",
    "InvalidValueError",
    "KlipperConfigParser",
    "MachineConfigParser",
    "MalformedConfigError",
    "MissingEstopSectionError",
    "MissingRequiredKeywordError",
    "MultipleExtrudersError",
    "UndefinedKeywordError",
    "UndefinedMcuError",
    "UnknownStepperError",
    "UnsupportedSectionError",
    "chip_for_board",
    "derive_axis_letter",
    "derive_fan_name",
    "derive_heater_name",
    "derive_heater_sensor_id",
    "derive_spindle_name",
    "parse_config",
    "split_pin",
]
