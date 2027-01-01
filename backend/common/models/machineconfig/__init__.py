"""Data model package for the ``machineconfig`` module.

Split into three files so the input graph, the LinuxCNC output
model, and the canonical ``hardware.json`` v2 shape are each
isolated:

* :mod:`.KlipperModels` — the input-side graph produced by the
  strict parser from a Klipper ``.cfg``.
* :mod:`.LinuxCNCModels` — the output-side model with
  :class:`~.LinuxCNCModels.Axis` owning a
  :class:`list` of :class:`~.LinuxCNCModels.Joint` objects.
* :mod:`.HardwareJsonModels` — the canonical ``hardware.json``
  v2 shape with flat ids and cross-reference validation.

The INI renderer (:mod:`backend.services.machineconfig.ini_generator`)
consumes :class:`~.LinuxCNCModels.Axis` and
:class:`~.LinuxCNCModels.Joint`; the parser produces
:class:`~.KlipperModels.MachineConfigGraph`. The bridge between the
two is :class:`~.LinuxCNCModels.AxisBuilder`. The
hardware.json payload is produced by
:mod:`backend.services.machineconfig.hardware_json_generator`
from the same parser output.
"""

from .HardwareJsonModels import (
    Adxl345 as HardwareAdxl345,
    Axis as HardwareAxis,
    AdaptivePurge as HardwareAdaptivePurge,
    FilamentChange as HardwareFilamentChange,
    Ams as HardwareAms,
    FirmwareRetraction as HardwareFirmwareRetraction,
    InputShaper as HardwareInputShaper,
    SkewCorrection as HardwareSkewCorrection,
    ZVirtualEndstop as HardwareZVirtualEndstop,
    Driver as HardwareDriver,
    Endstop as HardwareEndstop,
    Estop as HardwareEstop,
    Fan as HardwareFan,
    HardwareJson,
    BedMesh as HardwareBedMesh,
    AnalogInput as HardwareAnalogInput,
    InputPin as HardwareInputPin,
    OutputPin as HardwareOutputPin,
    Probe as HardwareProbe,
    Stepper as HardwareStepper,
    TemperatureSensor,
    Tool as HardwareTool,
    ToolLengthSensor as HardwareToolLengthSensor,
    model_validate as validate_hardware_json,
    to_dict as hardware_json_to_dict,
)
from .KlipperModels import (
    ConnectionType,
    EndstopSwitch,
    Estop,
    Extruder,
    Fan,
    Heater,
    HeaterFan,
    ControllerFan,
    TemperatureFan,
    MachineConfig,
    MachineConfigGraph,
    MCU,
    Printer,
    BedMesh,
    SafeZHome,
    Ams,
    AmsSlot,
    IoStepper,
    AdaptivePurge,
    FilamentChange,
    FirmwareRetraction,
    InputShaper,
    Adxl345,
    HomingOverride,
    AnalogInput,
    InputPin,
    Neopixel,
    ZTilt,
    OutputPin,
    Probe,
    TemperatureSensorConfig,
    SpindleAnalog,
    SpindleDigital,
    Stepper,
    TMC2209,
    ToolLengthSensor,
    connection_to_hal_type,
)
from .LinuxCNCModels import (
    AXIS_ORDER,
    Axis,
    IniConfig,
    Joint,
    JointType,
)

__all__ = [
    "AXIS_ORDER",
    "Axis",
    "ConnectionType",
    "EndstopSwitch",
    "Estop",
    "Extruder",
    "Fan",
    "HardwareAdxl345",
    "HardwareAxis",
    "HardwareAdaptivePurge",
    "HardwareFilamentChange",
    "HardwareAms",
    "HardwareFirmwareRetraction",
    "HardwareInputShaper",
    "HardwareSkewCorrection",
    "HardwareZVirtualEndstop",
    "HardwareDriver",
    "HardwareEndstop",
    "HardwareEstop",
    "HardwareFan",
    "HardwareJson",
    "HardwareBedMesh",
    "HardwareAnalogInput",
    "HardwareInputPin",
    "HardwareOutputPin",
    "HardwareProbe",
    "HardwareStepper",
    "HardwareTool",
    "HardwareToolLengthSensor",
    "Heater",
    "HeaterFan",
    "ControllerFan",
    "TemperatureFan",
    "IniConfig",
    "Joint",
    "JointType",
    "MCU",
    "MachineConfig",
    "MachineConfigGraph",
    "Printer",
    "BedMesh",
    "SafeZHome",
    "FilamentChange",
    "AdaptivePurge",
    "Ams",
    "AmsSlot",
    "IoStepper",
    "FirmwareRetraction",
    "InputShaper",
    "Adxl345",
    "HomingOverride",
    "ZTilt",
    "Neopixel",
    "AnalogInput",
    "InputPin",
    "OutputPin",
    "Probe",
    "SpindleAnalog",
    "SpindleDigital",
    "Stepper",
    "TemperatureSensor",
    "TemperatureSensorConfig",
    "TMC2209",
    "ToolLengthSensor",
    "connection_to_hal_type",
    "hardware_json_to_dict",
    "validate_hardware_json",
]
