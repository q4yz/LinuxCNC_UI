"""IO section parsers: heater, spindles, pins, sensors, neopixel, fans."""

from __future__ import annotations

import configparser
import logging
import re

from machineconfig_schema import FAN_IGNORED_KEYS
from models.machineconfig import (
    Estop,
    Fan,
    Heater,
    HeaterFan,
    ControllerFan,
    TemperatureFan,
    InputPin,
    AnalogInput,
    Neopixel,
    OutputPin,
    SpindleAnalog,
    SpindleDigital,
    TemperatureSensorConfig,
)

from .errors import InvalidValueError
from .naming import derive_fan_name, derive_heater_name, split_pin

logger = logging.getLogger("backend.MachineConfigParser")

#: A HAL pin or signal name, as ``sensor_type: hal`` takes it.
_HAL_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]*$")


class IoSectionsMixin:
    """Mixin parsing heater, spindle, pin, sensor, neopixel, and fan sections."""

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_heater(
        self,
        section_name: str,
        section: configparser.SectionProxy,
    ) -> Heater:
        """Parse a non-extruder heater section (``[heater_bed]``,
        ``[heater_generic]``, ``[heater_generic chamber]``)."""
        return Heater(
            name=derive_heater_name(section_name),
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
    def _parse_spindle_analog(
        self,
        section_name: str,
        section: configparser.SectionProxy,
    ) -> SpindleAnalog:
        return SpindleAnalog(
            pwm_pin=self._optional_string(section, "pwm_pin"),
            enable_pin=self._optional_string(section, "enable_pin"),
            max_rpm=self._optional_float(section_name, section, "max_rpm"),
            min_rpm=self._optional_float(section_name, section, "min_rpm"),
        )

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_spindle_digital(
        self,
        section_name: str,
        section: configparser.SectionProxy,
    ) -> SpindleDigital:
        return SpindleDigital(
            max_rpm=self._optional_float(section_name, section, "max_rpm"),
            min_rpm=self._optional_float(section_name, section, "min_rpm"),
            spindle_number=self._optional_int(section_name, section, "spindle_number"),
            rpm_scale=self._optional_float(section_name, section, "rpm_scale"),
            run_pin=self._optional_string(section, "run_pin"),
            reverse_pin=self._optional_string(section, "reverse_pin"),
            speed_pin=self._optional_string(section, "speed_pin"),
            speed_fb_pin=self._optional_string(section, "speed_fb_pin"),
            at_speed_pin=self._optional_string(section, "at_speed_pin"),
            fault_pin=self._optional_string(section, "fault_pin"),
            is_connected_pin=self._optional_string(section, "is_connected_pin"),
            error_count_pin=self._optional_string(section, "error_count_pin"),
        )

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_duplicate_pin_override(
        self,
        section_name: str,
        section: configparser.SectionProxy,
    ) -> frozenset[str]:
        """Build the ``[duplicate_pin_override]`` allowlist.

        ``pins:`` is a comma-separated list of pin references, same
        grammar as any other pin field (an MCU prefix, optional
        modifiers). Stored normalised to ``"<mcu_id>:<pin_id>"`` —
        modifiers are stripped because a physical-pin collision is a
        property of the raw pin, not of how one particular caller
        happens to invert it; a bare pin (no ``mcu:`` prefix) defaults
        to ``"mcu"``, matching :class:`ParsedPin`'s own default.
        """
        raw = self._optional_string(section, "pins") or ""
        overrides: set[str] = set()
        for entry in raw.split(","):
            entry = entry.strip()
            if not entry:
                continue
            mcu_id, pin_id = split_pin(entry)
            if not pin_id:
                raise InvalidValueError(
                    section_name, "pins", entry, "a pin reference (e.g. 'par0:13')"
                )
            overrides.add(f"{mcu_id or 'mcu'}:{pin_id}")
        return frozenset(overrides)

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_estop(
        self,
        section_name: str,
        section: configparser.SectionProxy,
    ) -> Estop:
        """Build the machine's single :class:`Estop`.

        Both fields are optional pins, like every other component —
        an empty ``[estop]`` block (no keys at all) is valid and
        produces ``Estop(fault_pin=None, out_pin=None)``.
        """
        return Estop(
            fault_pin=self._optional_string(section, "fault_pin"),
            out_pin=self._optional_string(section, "out_pin"),
        )

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_output_pin(
        self,
        section_name: str,
        name: str,
        section: configparser.SectionProxy,
    ) -> OutputPin:
        """Build an :class:`OutputPin` (Klipper's keys and defaults).

        ``shutdown_value`` may only be 0: every pin falls back to Low
        when LinuxCNC or the board link is gone (``Safe State`` /
        ``Safe Duty``), never configurable. A switched output starts at
        0 or ``scale``; a PWM one anywhere in 0 ... ``scale``.
        """
        pwm_raw = self._optional_string(section, "pwm")
        pwm = self._optional_bool(section, "pwm")
        if pwm_raw is not None and pwm is None:
            raise InvalidValueError(section_name, "pwm", pwm_raw, "True or False")
        scale = self._optional_float(section_name, section, "scale")
        scale = 1.0 if scale is None else scale
        if scale <= 0:
            raise InvalidValueError(section_name, "scale", str(scale), "a number above 0")
        value = self._optional_float(section_name, section, "value") or 0.0
        if (pwm and not 0 <= value <= scale) or (not pwm and value not in (0.0, scale)):
            expected = f"0 ... {scale:g}" if pwm else f"0 or {scale:g}"
            raise InvalidValueError(section_name, "value", f"{value:g}", expected)
        shutdown = self._optional_float(section_name, section, "shutdown_value") or 0.0
        if shutdown != 0:
            raise InvalidValueError(
                section_name, "shutdown_value", f"{shutdown:g}",
                "0 — every pin falls back to Low when LinuxCNC or the board is gone",
            )
        cycle_time = self._optional_float(section_name, section, "cycle_time")
        cycle_time = 0.1 if cycle_time is None else cycle_time
        if cycle_time <= 0:
            raise InvalidValueError(section_name, "cycle_time", f"{cycle_time:g}", "seconds above 0")
        return OutputPin(
            name=name,
            pin=self._required_string(section_name, section, "pin"),
            pwm=bool(pwm),
            value=value,
            shutdown_value=0.0,
            cycle_time=cycle_time,
            scale=scale,
        )

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_input_pin(
        self,
        section_name: str,
        name: str,
        section: configparser.SectionProxy,
    ) -> InputPin:
        """Build an :class:`InputPin`; the G-code keys keep their lines
        (comment lines and blanks dropped)."""
        return InputPin(
            name=name,
            pin=self._required_string(section_name, section, "pin"),
            rising_ngc=self._ngc_lines(section, "rising_ngc"),
            falling_ngc=self._ngc_lines(section, "falling_ngc"),
            rising_halpin_set=self._halpin_sets(section_name, section, "rising_halpin_set"),
            falling_halpin_set=self._halpin_sets(section_name, section, "falling_halpin_set"),
        )

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_analog_input(
        self,
        section_name: str,
        name: str,
        section: configparser.SectionProxy,
    ) -> AnalogInput:
        """Build an :class:`AnalogInput` (0..1 ADC reading on any MCU)."""
        scale = self._optional_float(section_name, section, "scale")
        scale = 1.0 if scale is None else scale
        offset = self._optional_float(section_name, section, "offset")
        offset = 0.0 if offset is None else offset
        update_hz = self._optional_int(section_name, section, "update_hz")
        update_hz = 20 if update_hz is None else update_hz
        if not 1 <= update_hz <= 200:
            raise InvalidValueError(section_name, "update_hz", str(update_hz), "an integer from 1 to 200")
        return AnalogInput(
            name=name,
            pin=self._required_string(section_name, section, "pin"),
            scale=scale,
            offset=offset,
            update_hz=update_hz,
        )

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_temperature_sensor(
        self,
        section_name: str,
        name: str,
        section: configparser.SectionProxy,
    ) -> TemperatureSensorConfig:
        """Build a :class:`TemperatureSensorConfig`. ``temperature_host`` /
        ``temperature_mcu`` take no pin; with ``hal`` the pin is a HAL
        name, checked here; a board pin's MCU prefix is checked with
        every other pin afterwards."""
        sensor_type = self._required_string(section_name, section, "sensor_type")
        kind = sensor_type.strip().lower()
        # The first form of these (sensor_type: hal with the pin) stays
        # accepted: the same as the pin-less types that replaced it.
        legacy = {"rpi-monitor.cpu-temp": "temperature_host", "remora.mcu-temp": "temperature_mcu"}
        if kind == "hal" and (self._optional_string(section, "sensor_pin") or "").strip() in legacy:
            return TemperatureSensorConfig(
                name=name, sensor_type=legacy[(self._optional_string(section, "sensor_pin") or "").strip()],
                thermal_zone=self._optional_int(section_name, section, "thermal_zone"),
            )
        thermal_zone = self._optional_int(section_name, section, "thermal_zone")
        if thermal_zone is not None and kind != "temperature_host":
            raise InvalidValueError(
                section_name, "thermal_zone", str(thermal_zone), "only with sensor_type: temperature_host"
            )
        if thermal_zone is not None and thermal_zone < 0:
            raise InvalidValueError(section_name, "thermal_zone", str(thermal_zone), "a zone number, 0 or above")
        if kind in ("temperature_host", "temperature_mcu"):
            pin = self._optional_string(section, "sensor_pin")
            if pin is not None:
                raise InvalidValueError(
                    section_name, "sensor_pin", pin,
                    f"no sensor_pin — sensor_type: {kind} knows where it reads",
                )
            return TemperatureSensorConfig(name=name, sensor_type=kind, thermal_zone=thermal_zone)
        sensor = TemperatureSensorConfig(
            name=name,
            sensor_type=sensor_type,
            sensor_pin=self._required_string(section_name, section, "sensor_pin"),
        )
        if sensor.is_hal:
            sensor.sensor_type = "hal"
            if not _HAL_NAME.fullmatch(sensor.sensor_pin or ""):
                raise InvalidValueError(
                    section_name, "sensor_pin", sensor.sensor_pin,
                    "a HAL pin (rpi-monitor.cpu-temp) or signal name",
                )
        return sensor

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _halpin_sets(
        self, section_name: str, section: configparser.SectionProxy, key: str
    ) -> list[tuple[str, float]]:
        """``<output_pin>, <value>``, one per line. Whether the output
        exists and takes that value is the validator's job."""
        if key not in section:
            return []
        sets: list[tuple[str, float]] = []
        for line in section[key].splitlines():
            if not line.strip():
                continue
            target, _, raw_value = line.partition(",")
            try:
                sets.append((target.strip(), float(raw_value)))
            except ValueError:
                raise InvalidValueError(section_name, key, line.strip(), "'<output_pin>, <value>'") from None
            if not target.strip():
                raise InvalidValueError(section_name, key, line.strip(), "'<output_pin>, <value>'")
        return sets

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_neopixel(self, section_name: str, name: str, section: configparser.SectionProxy) -> Neopixel:
        """Build a :class:`Neopixel` (Klipper's keys and defaults).

        ``color_order``: R, G, B once each, W once for RGBW (``GRB``,
        ``GRBW``); a Klipper per-LED list must name one order. ``segments``
        (``1, 2-3`` or one per line): the LED groups, covering the chain
        without overlap; default one group, the whole chain.
        """
        count = self._optional_int(section_name, section, "chain_count")
        count = 1 if count is None else count
        if not 1 <= count <= 64:
            raise InvalidValueError(section_name, "chain_count", str(count), "1 ... 64 LEDs")
        raw_order = (self._optional_string(section, "color_order") or "GRB").upper()
        orders = {o.strip() for o in raw_order.split(",") if o.strip()}
        order = orders.pop() if len(orders) == 1 else ""
        if not order or sorted(order.replace("W", "")) != ["B", "G", "R"] or order.count("W") > 1 or len(order) not in (3, 4):
            raise InvalidValueError(section_name, "color_order", raw_order, "one order of R, G, B (and W), e.g. GRB or GRBW")
        segments: list[tuple[int, int]] = []
        raw_segments = self._ngc_lines(section, "segments")
        if raw_segments:
            for part in raw_segments.replace("\n", ",").split(","):
                part = part.strip()
                if not part:
                    continue
                try:
                    first, _, last = part.partition("-")
                    a, b = int(first), int(last or first)
                except ValueError:
                    raise InvalidValueError(section_name, "segments", part, "LED numbers like 1 or 2-3") from None
                if not 1 <= a <= b <= count:
                    raise InvalidValueError(section_name, "segments", part, f"LEDs 1 ... {count}")
                segments.append((a, b - a + 1))
            covered = sorted(i for a, n in segments for i in range(a, a + n))
            if covered != list(range(1, count + 1)):
                raise InvalidValueError(
                    section_name, "segments", raw_segments.replace("\n", ", "),
                    f"groups covering LEDs 1 ... {count} once each",
                )
        initial = []
        for color in ("RED", "GREEN", "BLUE", "WHITE"):
            value = self._optional_float(section_name, section, f"initial_{color}")
            value = 0.0 if value is None else value
            if not 0.0 <= value <= 1.0:
                raise InvalidValueError(section_name, f"initial_{color}", f"{value:g}", "0.0 ... 1.0")
            initial.append(value)
        return Neopixel(
            name=name,
            pin=self._required_string(section_name, section, "pin"),
            chain_count=count,
            color_order=order,
            segments=sorted(segments) or [(1, count)],
            initial=(initial[0], initial[1], initial[2], initial[3]),
        )

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_fan(
        self,
        section_name: str,
        section: configparser.SectionProxy,
    ) -> Fan:
        """Build a :class:`Fan` from a ``[fan]`` / ``[fan_generic foo]`` section.

        The canonical id is derived from the section header via
        :func:`derive_fan_name`. ``pin`` is required — the Remora
        board JSON needs a physical pin assignment for the PWM module.
        ``max_power`` is optional; the runtime scales it to 8-bit for
        the Remora ``PWM Max`` field when present.
        """
        self._log_ignored_fan_keys(section_name, section)
        pin = self._required_string(section_name, section, "pin")
        max_power = self._optional_float(section_name, section, "max_power")
        shutdown_speed = self._optional_float(section_name, section, "shutdown_speed")
        return Fan(
            name=derive_fan_name(section_name),
            pin=pin,
            max_power=max_power,
            shutdown_speed=shutdown_speed,
        )

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_heater_fan(
        self,
        section_name: str,
        section: configparser.SectionProxy,
    ) -> HeaterFan:
        """Build a :class:`HeaterFan` from a ``[heater_fan <name>]`` section.

        ``heater`` stays the *raw* Klipper heater section name
        (Klipper's own default, ``"extruder"``, when omitted) —
        resolving it to this compiler's canonical tool id is
        `hardware_json_generator`'s job, matching every other
        cross-reference (`.agent/component/fan.md`).
        """
        self._log_ignored_fan_keys(section_name, section)
        pin = self._required_string(section_name, section, "pin")
        return HeaterFan(
            name=derive_fan_name(section_name),
            pin=pin,
            max_power=self._optional_float(section_name, section, "max_power"),
            shutdown_speed=self._optional_float(section_name, section, "shutdown_speed"),
            heater=self._optional_string(section, "heater") or "extruder",
            heater_temp=self._optional_float(section_name, section, "heater_temp"),
            fan_speed=self._optional_float(section_name, section, "fan_speed"),
        )

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _speed(self, section_name: str, section: configparser.SectionProxy, key: str,
               default: float | None) -> float | None:
        value = self._optional_float(section_name, section, key)
        if value is None:
            return default
        if not 0.0 <= value <= 1.0:
            raise InvalidValueError(section_name, key, f"{value:g}", "0.0 ... 1.0")
        return value

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_controller_fan(
        self,
        section_name: str,
        section: configparser.SectionProxy,
    ) -> ControllerFan:
        """``[controller_fan <name>]``: ``fan_speed`` while the motors are
        enabled, ``idle_speed`` (default ``fan_speed``) ``idle_timeout`` s
        (default 30) after, then off."""
        self._log_ignored_fan_keys(section_name, section)
        for key in ("stepper", "heater"):
            if key in section:
                logger.info("[%s] %s: LinuxCNC enables every motor at once — the fan runs while the "
                            "machine is on", section_name, key)
        fan_speed = self._speed(section_name, section, "fan_speed", 1.0)
        assert fan_speed is not None
        idle_timeout = self._optional_float(section_name, section, "idle_timeout")
        if idle_timeout is not None and idle_timeout < 0:
            raise InvalidValueError(section_name, "idle_timeout", f"{idle_timeout:g}", "seconds, 0 or above")
        return ControllerFan(
            name=derive_fan_name(section_name),
            pin=self._required_string(section_name, section, "pin"),
            max_power=self._optional_float(section_name, section, "max_power"),
            shutdown_speed=self._optional_float(section_name, section, "shutdown_speed"),
            fan_speed=fan_speed,
            idle_speed=self._speed(section_name, section, "idle_speed", None),
            idle_timeout=30.0 if idle_timeout is None else idle_timeout,
        )

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_temperature_fan(
        self,
        section_name: str,
        name: str,
        section: configparser.SectionProxy,
    ) -> tuple[TemperatureFan, TemperatureSensorConfig]:
        """``[temperature_fan <name>]``: the fan and the sensor it reads
        (a ``[temperature_sensor <name>]`` of its own: in the plot too)."""
        self._log_ignored_fan_keys(section_name, section)
        control = (self._optional_string(section, "control") or "watermark").strip().lower()
        if control not in ("watermark", "pid"):
            raise InvalidValueError(section_name, "control", control, "watermark or pid")
        if control == "pid":
            logger.warning("[%s] control: pid — runs as a watermark (on / off around target_temp)", section_name)
        sensor = self._parse_temperature_sensor(section_name, name, section)
        target = self._optional_float(section_name, section, "target_temp")
        max_delta = self._optional_float(section_name, section, "max_delta")
        if max_delta is not None and max_delta < 0:
            raise InvalidValueError(section_name, "max_delta", f"{max_delta:g}", "°C, 0 or above")
        min_speed = self._speed(section_name, section, "min_speed", 0.3)
        max_speed = self._speed(section_name, section, "max_speed", 1.0)
        assert min_speed is not None and max_speed is not None
        if min_speed > max_speed:
            raise InvalidValueError(section_name, "min_speed", f"{min_speed:g}", f"at most max_speed ({max_speed:g})")
        fan = TemperatureFan(
            name=derive_fan_name(section_name),
            pin=self._required_string(section_name, section, "pin"),
            max_power=self._optional_float(section_name, section, "max_power"),
            shutdown_speed=self._optional_float(section_name, section, "shutdown_speed"),
            sensor=sensor.name,
            target_temp=40.0 if target is None else target,
            max_delta=2.0 if max_delta is None else max_delta,
            min_speed=min_speed,
            max_speed=max_speed,
        )
        return fan, sensor

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    @staticmethod
    def _log_ignored_fan_keys(
        section_name: str,
        section: configparser.SectionProxy,
    ) -> None:
        """Shared between ``[fan]`` and ``[heater_fan]`` — both accept
        the same "real Klipper keyword, no Remora equivalent" set."""
        for key in FAN_IGNORED_KEYS:
            if key in section:
                logger.info(
                    "Ignoring [%s] %s: it has no Remora equivalent",
                    section_name,
                    key,
                )
