"""Modular machine-configuration parser package."""

from __future__ import annotations

import logging

from .core import KlipperConfigParser, MachineConfigParser, parse_config
from .errors import (
    ConfigValidationError,
    DuplicateFanError,
    DuplicateHeaterError,
    DuplicateMcuSectionError,
    DuplicateSpindleError,
    DuplicateStepperPinError,
    DuplicateTemperatureSensorError,
    InvalidConnectionError,
    InvalidValueError,
    MalformedConfigError,
    MissingEstopSectionError,
    MissingRequiredKeywordError,
    MultipleExtrudersError,
    UndefinedKeywordError,
    UndefinedMcuError,
    UnknownStepperError,
    UnsupportedSectionError,
    _wrap_configparser_error,
)
from .naming import (
    chip_for_board,
    derive_axis_letter,
    derive_fan_name,
    derive_heater_name,
    derive_heater_sensor_id,
    derive_spindle_name,
    split_pin,
)
from .primitives import (
    _drop_indented_comments,
    _find_section_name_for_mcu,
    _option_present,
    _option_stripped,
)
from .sections_calibration import HOST_ADXL_RATES, NODE_ADXL_RATES

logger = logging.getLogger("backend.MachineConfigParser")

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
