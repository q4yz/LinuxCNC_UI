"""Typed records of a ``hardware.json`` payload (the HAL compiler, the
machine backend's calibration / homing, the G-code converter).

The payload itself stays a plain dict (no :class:`HardwareJson` around
it): only the records the mappers work on are validated into their
models, so a mapper reads ``led.chain_count`` instead of
``int(led.get("chain_count") or 1)``, and a default lives in one place,
the model. A record that is not a dict is skipped (as before); a dict
that is not a valid record raises :class:`pydantic.ValidationError`.

:class:`MachineValidator` keeps reading the raw dicts: its job is to
report what is wrong with an untyped payload, not to stop at the first
field that does not validate.
"""
from __future__ import annotations

from typing import Any, Mapping, TypeVar

from pydantic import BaseModel

from models.machineconfig.HardwareJsonModels import (
    Adxl345,
    Axis,
    BedMesh,
    Driver,
    Endstop,
    Estop,
    Fan,
    AdaptivePurge,
    FilamentChange,
    Ams,
    FirmwareRetraction,
    HomingOverride,
    AnalogInput,
    InputPin,
    InputShaper,
    IoStepperJson,
    Led,
    McuInfo,
    OutputPin,
    Probe,
    SkewCorrection,
    Stepper,
    TemperatureSensor,
    Tool,
    ToolLengthSensor,
    ZTilt,
    ZVirtualEndstop,
    SafeZHome,
)

M = TypeVar("M", bound=BaseModel)


class HardwareRecords:
    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def many(payload: Mapping[str, Any], key: str, model: type[M]) -> list[M]:
        return [model.model_validate(r) for r in payload.get(key) or [] if isinstance(r, dict)]

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def one(payload: Mapping[str, Any], key: str, model: type[M]) -> M | None:
        record = payload.get(key)
        return model.model_validate(record) if isinstance(record, dict) else None

    # -- lists ------------------------------------------------------------- #

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def axes(payload: Mapping[str, Any]) -> list[Axis]:
        return HardwareRecords.many(payload, "axes", Axis)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def joints(payload: Mapping[str, Any]) -> list[Stepper]:
        return HardwareRecords.many(payload, "joints", Stepper)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def drivers(payload: Mapping[str, Any]) -> list[Driver]:
        return HardwareRecords.many(payload, "drivers", Driver)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def endstops(payload: Mapping[str, Any]) -> list[Endstop]:
        return HardwareRecords.many(payload, "endstops", Endstop)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def tools(payload: Mapping[str, Any]) -> list[Tool]:
        return HardwareRecords.many(payload, "tools", Tool)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def temperature_sensors(payload: Mapping[str, Any]) -> list[TemperatureSensor]:
        return HardwareRecords.many(payload, "temperature_sensors", TemperatureSensor)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def fans(payload: Mapping[str, Any]) -> list[Fan]:
        return HardwareRecords.many(payload, "fans", Fan)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def mcus(payload: Mapping[str, Any]) -> list[McuInfo]:
        return HardwareRecords.many(payload, "mcus", McuInfo)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def leds(payload: Mapping[str, Any]) -> list[Led]:
        return HardwareRecords.many(payload, "leds", Led)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def output_pins(payload: Mapping[str, Any]) -> list[OutputPin]:
        return HardwareRecords.many(payload, "output_pins", OutputPin)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def input_pins(payload: Mapping[str, Any]) -> list[InputPin]:
        return HardwareRecords.many(payload, "input_pins", InputPin)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def io_steppers(payload: Mapping[str, Any]) -> list[IoStepperJson]:
        return HardwareRecords.many(payload, "io_steppers", IoStepperJson)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def analog_inputs(payload: Mapping[str, Any]) -> list[AnalogInput]:
        return HardwareRecords.many(payload, "analog_inputs", AnalogInput)

    # -- single sections ---------------------------------------------------- #

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def estop(payload: Mapping[str, Any]) -> Estop | None:
        return HardwareRecords.one(payload, "estop", Estop)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def probe(payload: Mapping[str, Any]) -> Probe | None:
        return HardwareRecords.one(payload, "probe", Probe)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def tool_length_sensor(payload: Mapping[str, Any]) -> ToolLengthSensor | None:
        return HardwareRecords.one(payload, "tool_length_sensor", ToolLengthSensor)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def bed_mesh(payload: Mapping[str, Any]) -> BedMesh | None:
        return HardwareRecords.one(payload, "bed_mesh", BedMesh)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def z_tilt(payload: Mapping[str, Any]) -> ZTilt | None:
        return HardwareRecords.one(payload, "z_tilt", ZTilt)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def z_virtual_endstop(payload: Mapping[str, Any]) -> ZVirtualEndstop | None:
        return HardwareRecords.one(payload, "z_virtual_endstop", ZVirtualEndstop)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def safe_z_home(payload: Mapping[str, Any]) -> SafeZHome | None:
        return HardwareRecords.one(payload, "safe_z_home", SafeZHome)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def firmware_retraction(payload: Mapping[str, Any]) -> FirmwareRetraction | None:
        return HardwareRecords.one(payload, "firmware_retraction", FirmwareRetraction)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def adaptive_purge(payload: Mapping[str, Any]) -> AdaptivePurge | None:
        return HardwareRecords.one(payload, "adaptive_purge", AdaptivePurge)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def filament_change(payload: Mapping[str, Any]) -> FilamentChange | None:
        return HardwareRecords.one(payload, "filament_change", FilamentChange)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def ams(payload: Mapping[str, Any]) -> Ams | None:
        return HardwareRecords.one(payload, "ams", Ams)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def homing_override(payload: Mapping[str, Any]) -> HomingOverride | None:
        return HardwareRecords.one(payload, "homing_override", HomingOverride)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def input_shaper(payload: Mapping[str, Any]) -> InputShaper | None:
        return HardwareRecords.one(payload, "input_shaper", InputShaper)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def skew_correction(payload: Mapping[str, Any]) -> SkewCorrection | None:
        return HardwareRecords.one(payload, "skew_correction", SkewCorrection)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @staticmethod
    def adxl345(payload: Mapping[str, Any]) -> Adxl345 | None:
        return HardwareRecords.one(payload, "adxl345", Adxl345)


__all__ = ["HardwareRecords"]
