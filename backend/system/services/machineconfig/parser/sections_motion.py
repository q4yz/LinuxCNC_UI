"""Motion section parsers: printer, stepper, endstop, extruder, tmc2209."""

from __future__ import annotations

import configparser
import logging

from machineconfig_schema import PRINTER_IGNORED_KEYS
from models.machineconfig import EndstopSwitch, Extruder, Printer, Stepper, TMC2209

from .errors import InvalidValueError
from .naming import derive_heater_name

logger = logging.getLogger("backend.MachineConfigParser")


class MotionSectionsMixin:
    """Mixin parsing printer, stepper, endstop, extruder, and TMC2209 sections."""

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_printer(
        self,
        section_name: str,
        section: configparser.SectionProxy,
    ) -> Printer:
        for key in PRINTER_IGNORED_KEYS:
            if key in section:
                logger.info(
                    "Ignoring [%s] %s: it has no LinuxCNC equivalent",
                    section_name,
                    key,
                )

        # corexy: still trivkins in LinuxCNC, the belt math is in HAL
        # (CoreXyHalMapper).
        kinematics = self._optional_string(section, "kinematics") or "cartesian"
        if kinematics not in ("cartesian", "corexy"):
            raise InvalidValueError(
                section_name,
                "kinematics",
                kinematics,
                "'cartesian' or 'corexy'",
            )
        return Printer(
            kinematics=kinematics,  # checked above
            max_velocity=self._optional_float(section_name, section, "max_velocity"),
            max_accel=self._optional_float(section_name, section, "max_accel"),
            max_z_velocity=self._optional_float(section_name, section, "max_z_velocity"),
            max_z_accel=self._optional_float(section_name, section, "max_z_accel"),
        )

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_stepper(
        self,
        axis: str,
        section_name: str,
        section: configparser.SectionProxy,
    ) -> Stepper:
        return Stepper(
            axis=axis,
            step_pin=self._optional_string(section, "step_pin"),
            dir_pin=self._optional_string(section, "dir_pin"),
            enable_pin=self._optional_string(section, "enable_pin"),
            rotation_distance=self._optional_float(
                section_name, section, "rotation_distance"
            ),
            microsteps=self._optional_int(section_name, section, "microsteps"),
            full_steps_per_rotation=self._optional_int(
                section_name, section, "full_steps_per_rotation"
            ),
            endstop_pin=self._optional_string(section, "endstop_pin"),
            position_endstop=self._optional_float(
                section_name, section, "position_endstop"
            ),
            position_min=self._optional_float(section_name, section, "position_min"),
            position_max=self._optional_float(section_name, section, "position_max"),
            homing_speed=self._optional_float(section_name, section, "homing_speed"),
            second_homing_speed=self._optional_float(section_name, section, "second_homing_speed"),
            homing_retract_dist=self._optional_float(section_name, section, "homing_retract_dist"),
            homing_positive_dir=self._strict_bool(section_name, section, "homing_positive_dir"),
            gear_ratio=self._gear_ratio(section_name, section),
            deadband=self._optional_float(section_name, section, "deadband"),
            pgain=self._optional_float(section_name, section, "pgain"),
        )

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_endstop(
        self,
        name: str,
        section_name: str,
        section: configparser.SectionProxy,
        stepper: Stepper,
    ) -> EndstopSwitch:
        switch_type = self._optional_string(section, "type") or "limit"
        if switch_type not in {"limit", "trigger"}:
            raise InvalidValueError(
                section_name,
                "type",
                switch_type,
                "'limit' or 'trigger'",
            )
        return EndstopSwitch(
            name=name,
            stepper=stepper,
            pin=self._optional_string(section, "pin"),
            position=self._optional_float(section_name, section, "position"),
            type=switch_type,
        )

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_extruder(
        self,
        section_name: str,
        section: configparser.SectionProxy,
    ) -> Extruder:
        return Extruder(
            name=derive_heater_name(section_name),
            step_pin=self._optional_string(section, "step_pin"),
            dir_pin=self._optional_string(section, "dir_pin"),
            enable_pin=self._optional_string(section, "enable_pin"),
            microsteps=self._optional_int(section_name, section, "microsteps"),
            rotation_distance=self._optional_float(
                section_name, section, "rotation_distance"
            ),
            full_steps_per_rotation=self._optional_int(
                section_name, section, "full_steps_per_rotation"
            ),
            gear_ratio=self._gear_ratio(section_name, section),
            min_extrude_temp=self._optional_float(section_name, section, "min_extrude_temp"),
            pressure_advance=self._non_negative(section_name, section, "pressure_advance", 0.0),
            pressure_advance_smooth_time=self._non_negative(section_name, section, "pressure_advance_smooth_time", 0.040),
            nozzle_diameter=self._optional_float(
                section_name, section, "nozzle_diameter"
            ),
            filament_diameter=self._optional_float(
                section_name, section, "filament_diameter"
            ),
            max_extrude_only_velocity=self._positive_or_none(section_name, section, "max_extrude_only_velocity"),
            max_extrude_only_accel=self._positive_or_none(section_name, section, "max_extrude_only_accel"),
            max_extrude_cross_section=self._positive_or_none(section_name, section, "max_extrude_cross_section"),
            heater_pin=self._optional_string(section, "heater_pin"),
            sensor_type=self._optional_string(section, "sensor_type"),
            sensor_pin=self._optional_string(section, "sensor_pin"),
            control=self._optional_string(section, "control"),
            pid_Kp=self._optional_float(section_name, section, "pid_Kp"),
            pid_Ki=self._optional_float(section_name, section, "pid_Ki"),
            pid_Kd=self._optional_float(section_name, section, "pid_Kd"),
            min_temp=self._optional_float(section_name, section, "min_temp"),
            max_temp=self._optional_float(section_name, section, "max_temp"),
            max_power=self._max_power(section_name, section),
        )

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_tmc2209(
        self,
        stepper: str,
        section_name: str,
        section: configparser.SectionProxy,
    ) -> TMC2209:
        return TMC2209(
            stepper=stepper,
            uart_pin=self._optional_string(section, "uart_pin"),
            run_current=self._optional_float(section_name, section, "run_current"),
            stealthchop_threshold=self._optional_int(
                section_name, section, "stealthchop_threshold"
            ),
            microsteps=self._optional_int(section_name, section, "microsteps"),
            interpolate=self._optional_bool(section, "interpolate"),
            hold_current=self._optional_float(section_name, section, "hold_current"),
            sense_resistor=self._optional_float(section_name, section, "sense_resistor"),
            diag_pin=self._optional_string(section, "diag_pin"),
            driver_sgthrs=self._sgthrs(section_name, section),
        )

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _sgthrs(self, section_name: str, section: configparser.SectionProxy) -> int | None:
        value = self._optional_int(section_name, section, "driver_SGTHRS")
        if value is not None and not 0 <= value <= 255:
            raise InvalidValueError(section_name, "driver_SGTHRS", str(value), "0 … 255")
        return value
