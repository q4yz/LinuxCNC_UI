"""Core ``MachineConfigParser`` orchestrator and ``parse_config`` entry point."""

from __future__ import annotations

import configparser
from io import StringIO
from pathlib import Path

from machineconfig_schema import SectionKind, schema_for_section
from models.machineconfig import (
    AmsSlot,
    AdaptivePurge,
    FilamentChange,
    FirmwareRetraction,
    MachineConfigGraph,
    ToolLengthSensor,
)

from .errors import (
    DuplicateMcuSectionError,
    DuplicateTemperatureSensorError,
    InvalidValueError,
    UnknownStepperError,
    UnsupportedSectionError,
    _wrap_configparser_error,
)
from .naming import derive_axis_letter, derive_spindle_name
from .primitives import (
    PrimitivesMixin,
    _drop_indented_comments,
    _find_section_name_for_mcu,
)
from .sections_calibration import CalibrationSectionsMixin
from .sections_io import IoSectionsMixin
from .sections_mcu import McuSectionsMixin
from .sections_motion import MotionSectionsMixin
from .validators import ValidatorsMixin


class MachineConfigParser(
    MotionSectionsMixin,
    IoSectionsMixin,
    CalibrationSectionsMixin,
    McuSectionsMixin,
    ValidatorsMixin,
    PrimitivesMixin,
):
    """Parse a Klipper-style INI file into a strict dataclass graph.

    The source may be supplied at construction or to :meth:`parse`. Supplying
    it to :meth:`parse` makes one parser instance reusable without retaining
    any state from the previous profile.
    """

    def __init__(self, source_path: str | Path | None = None) -> None:
        self.source_path = Path(source_path) if source_path is not None else None

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def parse(self, source_path: str | Path | None = None) -> MachineConfigGraph:
        """Read ``source_path``, validate it, and return its linked graph."""

        path = Path(source_path) if source_path is not None else self.source_path
        if path is None:
            raise ValueError("A configuration source path is required")
        if not path.exists() or not path.is_file():
            raise FileNotFoundError(f"Configuration file not found: {path}")

        parser = self._new_ini_parser()
        text = _drop_indented_comments(path.read_text(encoding="utf-8"))
        try:
            parser.read_file(StringIO(text), source=str(path))
        except configparser.Error as exc:
            raise _wrap_configparser_error(exc) from exc
        return self._build_graph(parser)

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def parse_string(
        self,
        content: str,
        *,
        source: str = "<string>",
    ) -> MachineConfigGraph:
        """Validate in-memory configuration text; useful for API/tests."""

        parser = self._new_ini_parser()
        try:
            parser.read_file(StringIO(_drop_indented_comments(content)), source=source)
        except configparser.Error as exc:
            raise _wrap_configparser_error(exc) from exc
        return self._build_graph(parser)

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    @staticmethod
    def _new_ini_parser() -> configparser.ConfigParser:
        parser = configparser.ConfigParser(
            interpolation=None,
            inline_comment_prefixes=("#", ";"),
            empty_lines_in_values=False,
            strict=True,
        )
        # Klipper's PID names use a capital K (pid_Kp/Ki/Kd). Preserving case
        # lets the schema reject misspellings instead of silently normalising.
        parser.optionxform = str  # documented configparser case-sensitivity idiom
        return parser

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _build_graph(self, parser: configparser.ConfigParser) -> MachineConfigGraph:
        graph = MachineConfigGraph()
        pending_endstops: list[tuple[str, str, configparser.SectionProxy]] = []
        # Order in which heater-shaped sections appear in the source file.
        # Used at the end for duplicate-name detection so the error
        # message points at the second occurrence rather than the first.
        heater_section_order: list[str] = []
        # Order in which fan-shaped sections appear in the source file.
        # Same rationale as ``heater_section_order``.
        fan_section_order: list[str] = []
        # Order in which digital-spindle sections appear in the source
        # file. Same rationale as ``heater_section_order`` — used for
        # duplicate-id detection in ``_validate_spindle_uniqueness``.
        spindle_section_order: list[str] = []
        # [ams_slot <n>]: attached to [ams] once every section is read
        ams_slots: list[tuple[str, AmsSlot]] = []
        self._ams_enable = None

        for section_name in parser.sections():
            section_schema = schema_for_section(section_name)
            if section_schema is None:
                raise UnsupportedSectionError(section_name)

            section = parser[section_name]
            self._validate_keywords(section_name, section, section_schema.allowed_keys)

            if section_schema.kind in (SectionKind.MCU, SectionKind.IO_BOARD):
                mcu = (
                    self._parse_io_board(section_name, section)
                    if section_schema.kind is SectionKind.IO_BOARD
                    else self._parse_mcu(section_name, section)
                )
                if section_schema.object_name in graph.mcus:
                    existing_section = _find_section_name_for_mcu(
                        section_schema.object_name,
                        graph.mcus,
                    )
                    raise DuplicateMcuSectionError(
                        existing_section or section_name,
                        section_name,
                        section_schema.object_name,
                    )
                graph.mcus[section_schema.object_name] = mcu
                continue

            if section_schema.kind is SectionKind.PRINTER:
                graph.printer = self._parse_printer(section_name, section)
            elif section_schema.kind is SectionKind.STEPPER:
                graph.steppers[section_schema.object_name] = self._parse_stepper(
                    derive_axis_letter(section_schema.object_name),
                    section_name,
                    section,
                )
            elif section_schema.kind is SectionKind.ENDSTOP_SWITCH:
                pending_endstops.append(
                    (section_schema.object_name, section_name, section)
                )
            elif section_schema.kind is SectionKind.EXTRUDER:
                self._validate_heater_fields(section_name, section)
                self._validate_pid_keys_if_pid(section_name, section)
                heater = self._parse_extruder(section_name, section)
                heater_section_order.append(section_name)
                graph.heaters[heater.name] = heater
            elif section_schema.kind is SectionKind.HEATER:
                self._validate_heater_fields(section_name, section)
                self._validate_pid_keys_if_pid(section_name, section)
                heater = self._parse_heater(section_name, section)
                heater_section_order.append(section_name)
                graph.heaters[heater.name] = heater
            elif section_schema.kind is SectionKind.SPINDLE:
                spindle = self._parse_spindle_digital(section_name, section)
                spindle_id = derive_spindle_name(section_name)
                graph.spindle_digitals[spindle_id] = spindle
                spindle_section_order.append(section_name)
            elif section_schema.kind is SectionKind.SPINDLE_ANALOG:
                graph.spindle_analog = self._parse_spindle_analog(
                    section_name, section
                )
            elif section_schema.kind is SectionKind.TMC2209:
                graph.tmc2209s[section_schema.object_name] = self._parse_tmc2209(
                    section_schema.object_name,
                    section_name,
                    section,
                )
            elif section_schema.kind is SectionKind.FAN:
                fan = self._parse_fan(section_name, section)
                graph.fans[fan.name] = fan
                fan_section_order.append(section_name)
            elif section_schema.kind is SectionKind.HEATER_FAN:
                heater_fan = self._parse_heater_fan(section_name, section)
                graph.heater_fans[heater_fan.name] = heater_fan
            elif section_schema.kind is SectionKind.CONTROLLER_FAN:
                controller_fan = self._parse_controller_fan(section_name, section)
                graph.controller_fans[controller_fan.name] = controller_fan
            elif section_schema.kind is SectionKind.TEMPERATURE_FAN:
                temperature_fan, fan_sensor = self._parse_temperature_fan(
                    section_name, section_schema.object_name, section
                )
                if fan_sensor.name in graph.temperature_sensors:
                    raise DuplicateTemperatureSensorError(
                        f"temperature_sensor {fan_sensor.name}", section_name, fan_sensor.name
                    )
                graph.temperature_fans[temperature_fan.name] = temperature_fan
                graph.temperature_sensors[fan_sensor.name] = fan_sensor
            elif section_schema.kind is SectionKind.DUPLICATE_PIN_OVERRIDE:
                graph.duplicate_pin_overrides = self._parse_duplicate_pin_override(
                    section_name, section
                )
            elif section_schema.kind is SectionKind.ESTOP:
                graph.estop = self._parse_estop(section_name, section)
            elif section_schema.kind is SectionKind.PROBE:
                graph.probe = self._parse_probe(section_name, section)
            elif section_schema.kind is SectionKind.NEOPIXEL:
                led = self._parse_neopixel(section_name, section_schema.object_name, section)
                graph.neopixels[led.name] = led
            elif section_schema.kind is SectionKind.Z_TILT:
                graph.z_tilt = self._parse_z_tilt(section_name, section)
            elif section_schema.kind is SectionKind.HOMING_OVERRIDE:
                graph.homing_override = self._parse_homing_override(section_name, section)
            elif section_schema.kind is SectionKind.BED_MESH:
                graph.bed_mesh = self._parse_bed_mesh(section_name, section)
            elif section_schema.kind is SectionKind.SAFE_Z_HOME:
                graph.safe_z_home = self._parse_safe_z_home(section_name, section)
            elif section_schema.kind is SectionKind.INPUT_SHAPER:
                graph.input_shaper = self._parse_input_shaper(section_name, section)
            elif section_schema.kind is SectionKind.SKEW_CORRECTION:
                graph.skew_xy_factor = self._parse_skew(section_name, section)
            elif section_schema.kind is SectionKind.ADXL345:
                graph.adxl345 = self._parse_adxl345(section_name, section)
            elif section_schema.kind is SectionKind.FIRMWARE_RETRACTION:
                graph.firmware_retraction = self._parse_float_section(section_name, section, FirmwareRetraction())
            elif section_schema.kind is SectionKind.FILAMENT_CHANGE:
                graph.filament_change = self._parse_float_section(section_name, section, FilamentChange())
            elif section_schema.kind is SectionKind.ADAPTIVE_PURGE:
                purge = self._parse_float_section(section_name, section, AdaptivePurge())
                for key in ("purge_height", "purge_amount", "flow_rate"):
                    if getattr(purge, key) <= 0:
                        raise InvalidValueError(section_name, key, str(getattr(purge, key)), "a number above 0")
                graph.adaptive_purge = purge
            elif section_schema.kind is SectionKind.AMS:
                graph.ams = self._parse_ams(section_name, section)
            elif section_schema.kind is SectionKind.AMS_SLOT:
                ams_slots.append((section_name, self._parse_ams_slot(section_name, section_schema.object_name, section)))
            elif section_schema.kind is SectionKind.IO_STEPPER:
                graph.io_steppers[section_schema.object_name] = self._parse_io_stepper(
                    section_name, section_schema.object_name, section)
            elif section_schema.kind is SectionKind.OUTPUT_PIN:
                output_pin = self._parse_output_pin(section_name, section_schema.object_name, section)
                graph.output_pins[output_pin.name] = output_pin
            elif section_schema.kind is SectionKind.INPUT_PIN:
                input_pin = self._parse_input_pin(section_name, section_schema.object_name, section)
                graph.input_pins[input_pin.name] = input_pin
            elif section_schema.kind is SectionKind.ANALOG_INPUT:
                analog_in = self._parse_analog_input(section_name, section_schema.object_name, section)
                graph.analog_inputs[analog_in.name] = analog_in
            elif section_schema.kind is SectionKind.TEMPERATURE_SENSOR:
                sensor = self._parse_temperature_sensor(section_name, section_schema.object_name, section)
                if sensor.name in graph.temperature_sensors:  # a [temperature_fan]'s own
                    raise DuplicateTemperatureSensorError(f"temperature_fan {sensor.name}", section_name, sensor.name)
                graph.temperature_sensors[sensor.name] = sensor
            elif section_schema.kind is SectionKind.TOOL_LENGTH_SENSOR:
                graph.tool_length_sensor = ToolLengthSensor(
                    pin=self._optional_string(section, "pin"),
                )

        # Resolve after all sections are parsed so an endstop may appear before
        # its target stepper in the source file.
        for name, section_name, section in pending_endstops:
            target = self._required_string(section_name, section, "stepper")
            stepper = graph.find_stepper(target)
            if stepper is None:
                raise UnknownStepperError(section_name, target)
            switch = self._parse_endstop(name, section_name, section, stepper)
            graph.endstop_switches[name] = switch
            stepper.endstops.append(switch)

        # Post-parse validation runs after the graph is fully built so
        # every stepper's pins and every heater's name are known.
        # Both validations are cheap and produce structured errors.
        self._resolve_tmc_virtual_endstops(graph)
        self._validate_adxl345(graph)
        self._resolve_virtual_endstop(graph)
        self._validate_heater_uniqueness(graph, heater_section_order)
        self._validate_fan_uniqueness(graph, fan_section_order)
        self._validate_spindle_uniqueness(spindle_section_order)
        self._validate_temperature_sensor_uniqueness(graph)
        self._validate_stepper_pins(graph)
        self._finish_ams(graph, ams_slots)
        self._validate_all_pin_mcu_references(graph)
        self._validate_ams(graph)
        self._validate_io_steppers(graph)

        return graph


# Descriptive alias for clients that refer to the input dialect explicitly.
KlipperConfigParser = MachineConfigParser


# @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
def parse_config(source_path: str | Path) -> MachineConfigGraph:
    """Parse ``source_path`` using :class:`MachineConfigParser`."""

    return MachineConfigParser(source_path).parse()
