"""Cross-section validators and virtual endstop resolution."""

from __future__ import annotations

import configparser
import re
from typing import Any

from models.machineconfig import Extruder, MachineConfigGraph

from .errors import (
    DuplicateFanError,
    DuplicateHeaterError,
    DuplicateSpindleError,
    DuplicateStepperPinError,
    DuplicateTemperatureSensorError,
    InvalidValueError,
    MissingRequiredKeywordError,
    MultipleExtrudersError,
    UndefinedKeywordError,
    UndefinedMcuError,
)
from .naming import (
    derive_fan_name,
    derive_heater_name,
    derive_heater_sensor_id,
    derive_spindle_name,
    split_pin,
)
from .primitives import _option_present, _option_stripped

# Heater-shaped sections ALL must carry these three physical fields.
# Stepper fields are optional for extruders (some toolheads declare
# them on a separate ``[stepper_*]`` section); the heater fields are
# what make the section a heater at all.
_HEATER_REQUIRED_KEYS = ("heater_pin", "sensor_pin", "control")
# When control is "pid", these three are also required.
_PID_REQUIRED_KEYS = ("pid_Kp", "pid_Ki", "pid_Kd")


class ValidatorsMixin:
    """Mixin implementing section keyword checks and post-parse graph validators."""

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    @staticmethod
    def _validate_stepper_pins(graph: MachineConfigGraph) -> None:
        """Reject steppers that share any **motion** pin.

        Walks ``graph.steppers`` and tracks the first section that
        claimed each pin across the motion slots
        (:attr:`Stepper.step_pin`, :attr:`Stepper.dir_pin`,
        :attr:`Stepper.enable_pin`). A second stepper claiming the
        same pin raises :class:`DuplicateStepperPinError` with the
        offending pin, pin-key, and the two conflicting axes.

        ``endstop_pin`` is deliberately exempt: a home switch is an
        *input* several axes can legitimately read — the reference
        PrintNC wires one switch shared by X and Z, and the HAL
        compiler models that as one endstop entity referenced by
        both axes (one writer, two readers). One driver pin clocking
        two motors is the actual error; one switch feeding two axes
        is standard wiring.

        The check intentionally ignores ``None`` values (an unset pin
        is fine) and the extruder's own pins (extruders live on a
        different pin domain and do not participate in the stepper
        collision matrix). Multiple motors on one axis (e.g.
        ``[stepper_y]`` + ``[stepper_y1]``) must use distinct motion
        pins; the parser is the right place to enforce that.
        """

        pin_slots: tuple[tuple[str, str], ...] = (
            ("step_pin", "step_pin"),
            ("dir_pin", "dir_pin"),
            ("enable_pin", "enable_pin"),
        )
        # ``owners`` maps ``(pin_key, mcu_prefix, pin_value)`` ->
        # ``(axis_label, section_name)``. The MCU prefix is the
        # Klipper multi-MCU qualifier (``mcu_a:PF13`` -> ``"mcu_a"``,
        # bare ``PF13`` -> ``None``). Two steppers that share the same
        # raw pin string but address different transports (e.g.
        # one on the remora MCU, one on an RS-485 companion) are
        # therefore not flagged as duplicates — only same-prefix
        # collisions trigger the error.
        owners: dict[tuple[str, str | None, str], tuple[str, str]] = {}

        for section_name, stepper in graph.steppers.items():
            for attr_name, pin_key in pin_slots:
                pin_value = getattr(stepper, attr_name, None)
                if not pin_value:
                    continue
                mcu_prefix, raw_pin = split_pin(pin_value)
                if raw_pin is None:
                    continue
                key = (pin_key, mcu_prefix, raw_pin)
                existing = owners.get(key)
                if existing is not None:
                    prior_axis, _ = existing
                    raise DuplicateStepperPinError(
                        section=section_name,
                        pin_key=pin_key,
                        pin=pin_value,
                        axes=[prior_axis, stepper.axis],
                    )
                owners[key] = (stepper.axis, section_name)

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    @staticmethod
    def _validate_keywords(
        section_name: str,
        section: configparser.SectionProxy,
        allowed_keys: frozenset[str] | None,
    ) -> None:
        if allowed_keys is None:
            return
        for key in section:
            if key not in allowed_keys:
                raise UndefinedKeywordError(section_name, key)

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    @staticmethod
    def _validate_heater_fields(
        section_name: str,
        section: configparser.SectionProxy,
    ) -> None:
        """Every heater-shaped section must declare heater_pin, sensor_pin, control."""
        missing = [
            key for key in _HEATER_REQUIRED_KEYS if not _option_present(section, key)
        ]
        if missing:
            raise MissingRequiredKeywordError(section_name, missing)

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    @staticmethod
    def _validate_pid_keys_if_pid(
        section_name: str,
        section: configparser.SectionProxy,
    ) -> None:
        """When ``control`` is ``pid``, the three pid_* keys are mandatory."""
        control = _option_stripped(section, "control")
        if control is None or control.lower() != "pid":
            return
        missing = [
            key for key in _PID_REQUIRED_KEYS if not _option_present(section, key)
        ]
        if missing:
            raise MissingRequiredKeywordError(section_name, missing)

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    @staticmethod
    def _validate_heater_uniqueness(
        graph: MachineConfigGraph,
        heater_section_order: list[str],
    ) -> None:
        """Enforce two rules after all sections are parsed:

        1. At most one bare ``[extruder]`` section may exist. Bare
           extruders are the no-suffix form; numbered and named
           extruders are always allowed.
        2. No two sections may resolve to the same canonical heater
           name (catches ``[extruder 1]`` + ``[extruder1]``).
        """
        # Rule 1: multiple bare extruders.
        bare_extruders = [
            name for name in heater_section_order
            if name == "extruder"
        ]
        if len(bare_extruders) > 1:
            raise MultipleExtrudersError(bare_extruders)

        # Rule 2: duplicate canonical heater names. Walk in source
        # order so the error points at the second occurrence.
        seen: dict[str, str] = {}
        for section_name in heater_section_order:
            canonical = derive_heater_name(section_name)
            if canonical in seen:
                raise DuplicateHeaterError(seen[canonical], section_name, canonical)
            seen[canonical] = section_name

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    @staticmethod
    def _validate_fan_uniqueness(
        graph: MachineConfigGraph,
        fan_section_order: list[str],
    ) -> None:
        """Reject two fan sections that resolve to the same canonical id.

        Mirrors :meth:`_validate_heater_uniqueness` for the fan list.
        Duplicate canonical ids would produce duplicate ``hardware.json``
        records; the parser is the right place to enforce that.
        """
        seen: dict[str, str] = {}
        for section_name in fan_section_order:
            canonical = derive_fan_name(section_name)
            if canonical in seen:
                raise DuplicateFanError(
                    seen[canonical], section_name, canonical
                )
            seen[canonical] = section_name

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    @staticmethod
    def _resolve_tmc_virtual_endstops(graph: MachineConfigGraph) -> None:
        """Sensorless homing: ``endstop_pin: tmc2209_stepper_x:virtual_endstop``
        is the ``diag_pin`` of ``[tmc2209 stepper_x]`` — the driver raises
        DIAG on a stall (StallGuard, ``driver_SGTHRS``), an ordinary home
        switch input for LinuxCNC."""
        for name, stepper in graph.steppers.items():
            raw = (stepper.endstop_pin or "").strip()
            match = re.fullmatch(r"tmc2209_(\S+):virtual_endstop", raw, re.IGNORECASE)
            if not match:
                continue
            section = f"stepper_{name}"
            tmc = graph.tmc2209s.get(match.group(1))
            if tmc is None:
                raise InvalidValueError(section, "endstop_pin", raw, f"a [tmc2209 {match.group(1)}] section")
            if not tmc.diag_pin:
                raise InvalidValueError(f"tmc2209 {match.group(1)}", "diag_pin", "",
                                        "the MCU pin the driver's DIAG is wired to (sensorless homing)")
            if not tmc.driver_sgthrs:
                raise InvalidValueError(f"tmc2209 {match.group(1)}", "driver_SGTHRS", "",
                                        "a StallGuard threshold 1 … 255 (sensorless homing)")
            stepper.endstop_pin = tmc.diag_pin

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    @staticmethod
    def _resolve_virtual_endstop(graph: MachineConfigGraph) -> None:
        """Z homed on the probe (`.agent/component/probe.md`): Klipper's
        ``endstop_pin: probe:z_virtual_endstop`` — or the ``[probe]``
        pin itself as a Z endstop — means no Z home switch at all: a probe
        move finds the bed and Z is homed where it stands. Wiring the
        probe as a switch instead makes LinuxCNC abort homing ("probe
        tripped during non-probe move")."""
        probe_pin = split_pin(graph.probe.pin) if graph.probe is not None and graph.probe.pin else None
        for name, stepper in graph.steppers.items():
            raw = (stepper.endstop_pin or "").strip()
            if not raw or not name.lower().startswith("z"):
                if raw.lower() == "probe:z_virtual_endstop":
                    raise InvalidValueError(
                        f"stepper_{name}", "endstop_pin", raw, "probe:z_virtual_endstop on a Z stepper only"
                    )
                continue
            if raw.lower() == "probe:z_virtual_endstop":
                if probe_pin is None:
                    raise InvalidValueError(
                        f"stepper_{name}", "endstop_pin", raw,
                        "a [probe] section with a pin (probe:z_virtual_endstop is the probe)",
                    )
            elif probe_pin is None or split_pin(raw) != probe_pin:
                continue
            stepper.endstop_pin = None
            graph.z_virtual_endstop = True
            # Klipper: with the probe as the Z endstop, [probe] z_offset is
            # Z at the trigger point (position_endstop).
            z_offset = graph.probe.z_offset if graph.probe is not None else None
            if z_offset is not None:
                if stepper.position_endstop is not None and float(stepper.position_endstop) != z_offset:
                    raise InvalidValueError(
                        f"stepper_{name}", "position_endstop", str(stepper.position_endstop),
                        "unset: Z homes on the probe, [probe] z_offset is the trigger height",
                    )
                stepper.position_endstop = z_offset

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    @staticmethod
    def _validate_temperature_sensor_uniqueness(graph: MachineConfigGraph) -> None:
        """A ``[temperature_sensor NAME]`` must not take the id a heater's
        own sensor already has — both would be ``webgui.<id>``."""
        heater_sensors = {derive_heater_sensor_id(name): name for name in graph.heaters}
        for name in graph.temperature_sensors:
            if name in heater_sensors:
                raise DuplicateTemperatureSensorError(
                    heater_sensors[name], f"temperature_sensor {name}", name
                )

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    @staticmethod
    def _validate_spindle_uniqueness(spindle_section_order: list[str]) -> None:
        """Reject two digital-spindle sections that resolve to the same id.

        Mirrors :meth:`_validate_fan_uniqueness`. Two distinct section
        headers (e.g. ``[spindle]`` and ``[spindle]`` in different
        positions, or ``[spindle test]`` declared twice) would both
        resolve to ``"spindle_digital_test"``; the parser rejects that
        so the runtime never sees two tool records with the same id.
        """
        seen: dict[str, str] = {}
        for section_name in spindle_section_order:
            canonical = derive_spindle_name(section_name)
            if canonical in seen:
                raise DuplicateSpindleError(
                    seen[canonical], section_name, canonical
                )
            seen[canonical] = section_name

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    @staticmethod
    def _validate_adxl345(graph: MachineConfigGraph) -> None:
        """``cs_pin``: the accelerometer of a CAN node (Remora-m8p's node
        ADXL345 module); its SPI pins on that node too."""
        adxl = graph.adxl345
        if adxl is None or not adxl.cs_pin:
            return
        mcu_name, _ = split_pin(adxl.cs_pin)
        mcu = graph.mcus.get(mcu_name or "")
        if mcu is None or mcu.connection != "remora-can":
            raise InvalidValueError(
                "adxl345", "cs_pin", adxl.cs_pin,
                "a pin of a CAN node (<node>:PB12, an EBB42 / SB2209): the node firmware reads the sensor; "
                "an ADXL345 on the host's SPI takes spi_device and no cs_pin")
        for key, pin in (("spi_software_sclk_pin", adxl.sclk_pin), ("spi_software_mosi_pin", adxl.mosi_pin),
                         ("spi_software_miso_pin", adxl.miso_pin)):
            if pin and split_pin(pin)[0] not in (None, mcu_name):
                raise InvalidValueError("adxl345", key, pin, f"a pin of {mcu_name}, as cs_pin")

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    @staticmethod
    def _validate_ams(graph: Any) -> None:
        """The [ams] sensors must be [input_pin] sections (they are read as
        ``webgui.<name>``)."""
        ams = graph.ams
        if ams is None:
            return
        for key in ("toolhead_sensor", "hub_sensor"):
            name = getattr(ams, key)
            if name and name not in graph.input_pins:
                raise InvalidValueError("ams", key, name, "the name of an [input_pin] section (the filament switch)")
        if ams.buffer and ams.buffer not in graph.analog_inputs and ams.buffer not in graph.input_pins:
            raise InvalidValueError(
                "ams", "buffer", ams.buffer,
                "the name of an [analog_input] or [input_pin] section",
            )

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    @staticmethod
    def _validate_io_steppers(graph: Any) -> None:
        """An [io_stepper] has all its pins on one [io_board]; its
        ``stop_sensor`` is an [input_pin], on any board."""
        for name, motor in graph.io_steppers.items():
            section = f"io_stepper {name}"
            board: str | None = None
            for key in ("step_pin", "dir_pin", "enable_pin"):
                pin = getattr(motor, key)
                if not pin:
                    continue
                mcu_name, _ = split_pin(pin)
                mcu = graph.mcus.get(mcu_name or "mcu")
                if mcu is None or mcu.connection != "io_board":
                    raise InvalidValueError(section, key, pin, "a pin of an [io_board] (<board>:PB6)")
                board = board or mcu_name
                if mcu_name != board:
                    raise InvalidValueError(section, key, pin, f"a pin of {board}, as step_pin")
            if motor.stop_sensor and motor.stop_sensor not in graph.input_pins:
                raise InvalidValueError(section, "stop_sensor", motor.stop_sensor, "the name of an [input_pin] section")

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    @staticmethod
    def _validate_pin_mcu(
        section_name: str,
        key: str,
        pin: str | None,
        declared_mcus: list[str],
    ) -> None:
        """Reject a pin reference whose MCU prefix doesn't match a declared MCU.

        Bare pins (no ``:`` in their value) are accepted as implicit
        references to "the active remora MCU" — the compiler resolves
        them at emit time. Pins with a qualifier must match a section
        declared in the same profile; orphans raise
        :class:`UndefinedMcuError` with the source section, the
        schema key, and the list of valid MCU names so the operator
        can fix the typo in one glance.
        """
        mcu_name, _ = split_pin(pin)
        if mcu_name is None:
            return
        if mcu_name not in declared_mcus:
            raise UndefinedMcuError(
                section_name, key, mcu_name, declared_mcus
            )

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    @staticmethod
    def _validate_all_pin_mcu_references(graph: MachineConfigGraph) -> None:
        """Walk every pin-emitting section once to enforce MCU qualifiers.

        The check runs after the graph is fully built so the
        :attr:`MachineConfigGraph.mcus` dict is complete and the
        declared-MCU list is final. Errors point at the offending
        section + key, never at an unnamed record.
        """
        declared = list(graph.mcus.keys())
        for section_name, stepper in graph.steppers.items():
            for attr in ("step_pin", "dir_pin", "enable_pin", "endstop_pin"):
                pin = getattr(stepper, attr, None)
                ValidatorsMixin._validate_pin_mcu(
                    section_name, attr, pin, declared
                )
        for name, endstop in graph.endstop_switches.items():
            ValidatorsMixin._validate_pin_mcu(
                f"endstop_switch {name}", "pin", endstop.pin, declared
            )
        for section_name, heater in graph.heaters.items():
            is_extruder = isinstance(heater, Extruder)
            pin_keys = [
                "heater_pin",
                "sensor_pin",
            ]
            if is_extruder:
                pin_keys.extend(["step_pin", "dir_pin", "enable_pin"])
            for attr in pin_keys:
                pin = getattr(heater, attr, None)
                ValidatorsMixin._validate_pin_mcu(
                    section_name, attr, pin, declared
                )
        if graph.spindle_analog is not None:
            for attr in ("pwm_pin", "enable_pin"):
                ValidatorsMixin._validate_pin_mcu(
                    "spindle_analog",
                    attr,
                    getattr(graph.spindle_analog, attr, None),
                    declared,
                )
        for section_name, tmc in graph.tmc2209s.items():
            ValidatorsMixin._validate_pin_mcu(
                f"tmc2209 {section_name}",
                "uart_pin",
                tmc.uart_pin,
                declared,
            )
        for section_name, fan in graph.fans.items():
            ValidatorsMixin._validate_pin_mcu(
                section_name, "pin", fan.pin, declared
            )
        for section_name, heater_fan in graph.heater_fans.items():
            ValidatorsMixin._validate_pin_mcu(
                section_name, "pin", heater_fan.pin, declared
            )
        for section_name, other_fan in (*graph.controller_fans.items(), *graph.temperature_fans.items()):
            ValidatorsMixin._validate_pin_mcu(section_name, "pin", other_fan.pin, declared)
        if graph.estop is not None:
            for attr in ("fault_pin", "out_pin"):
                ValidatorsMixin._validate_pin_mcu(
                    "estop", attr, getattr(graph.estop, attr, None), declared
                )
        if graph.probe is not None:
            ValidatorsMixin._validate_pin_mcu(
                "probe", "pin", graph.probe.pin, declared
            )
        for name, io_pin in [*graph.output_pins.items(), *graph.input_pins.items(), *graph.analog_inputs.items()]:
            ValidatorsMixin._validate_pin_mcu(name, "pin", io_pin.pin, declared)
        for name, led in graph.neopixels.items():
            ValidatorsMixin._validate_pin_mcu(f"neopixel {name}", "pin", led.pin, declared)
        for name, sensor in graph.temperature_sensors.items():
            if sensor.is_board_pin:
                ValidatorsMixin._validate_pin_mcu(
                    f"temperature_sensor {name}", "sensor_pin", sensor.sensor_pin, declared
                )
        if graph.tool_length_sensor is not None:
            ValidatorsMixin._validate_pin_mcu(
                "tool_length_sensor", "pin", graph.tool_length_sensor.pin, declared
            )
        for name, motor in graph.io_steppers.items():
            for attr in ("step_pin", "dir_pin", "enable_pin"):
                ValidatorsMixin._validate_pin_mcu(f"io_stepper {name}", attr, getattr(motor, attr), declared)
        if graph.ams is not None:
            for attr in ("enable_pin", "enable_output"):
                ValidatorsMixin._validate_pin_mcu(
                    "ams", attr, getattr(graph.ams, attr, None), declared
                )
            for slot in graph.ams.slots:
                section = f"ams_slot {slot.index}"
                for attr in ("step_pin", "dir_pin", "enable_pin", "sensor_pin"):
                    ValidatorsMixin._validate_pin_mcu(
                        section, attr, getattr(slot, attr, None), declared
                    )
