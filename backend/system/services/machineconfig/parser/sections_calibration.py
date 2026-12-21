"""Calibration, homing, probing, and accessory section parsers."""

from __future__ import annotations

import configparser
import dataclasses
import re
from typing import Any

from core.homing_routine import AXIS_LETTERS, HomingRoutineError, parse_homing_routine
from models.machineconfig import (
    Ace,
    Adxl345,
    AmsSlot,
    AmsUnit,
    BedMesh,
    HomingOverride,
    InputShaper,
    Probe,
    SafeZHome,
    ZTilt,
)

from .errors import InvalidValueError, MissingRequiredKeywordError

#: An AMS node pin: ``PB_4`` / ``PB4``, before it ``!`` (invert), ``^`` (pull-up), ``~`` (pull-down).
_AMS_PIN = re.compile(r"^(?P<mods>[!^~]*)\s*P(?P<port>[A-K])_?(?P<num>\d{1,2})$")
#: The AMS node's step rate limit (half its 40 kHz tick).
AMS_MAX_STEP_RATE = 20000.0

#: ADXL345 output data rates: the node firmware's, the host driver's.
NODE_ADXL_RATES = (100, 200, 400, 800, 1600, 3200)
HOST_ADXL_RATES = (400, 800, 1600, 3200)


class CalibrationSectionsMixin:
    """Mixin parsing z_tilt, homing_override, input_shaper, skew, adxl345, ace, safe_z_home, bed_mesh, probe."""

    _SHAPER_TYPES = ("zv", "mzv", "zvd", "ei")

    #: [ace] keys that may be negative (machine coordinates).
    _ACE_SIGNED = frozenset({"park_x", "park_y", "cutter_start_x", "cutter_start_y", "cutter_end_x", "cutter_end_y"})
    #: [ace] keys that must be above 0 (speeds, lengths a move divides by).
    _ACE_POSITIVE = frozenset({
        "bowden_length", "feed_speed", "retract_speed", "approach_length", "approach_speed", "unload_length",
        "timeout", "cutter_speed", "load_speed", "purge_speed",
    })

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _xy_list(self, section_name: str, section: configparser.SectionProxy, key: str) -> list[tuple[float, float]]:
        """``X, Y`` per line (Klipper's multi-line lists)."""
        raw = self._ngc_lines(section, key)
        if raw is None:
            raise MissingRequiredKeywordError(section_name, key)
        out: list[tuple[float, float]] = []
        for line in raw.splitlines():
            parts = [p.strip() for p in line.split(",")]
            try:
                if len(parts) != 2:
                    raise ValueError
                out.append((float(parts[0]), float(parts[1])))
            except ValueError:
                raise InvalidValueError(section_name, key, line, "'X, Y' per line") from None
        return out

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_z_tilt(self, section_name: str, section: configparser.SectionProxy) -> ZTilt:
        """Build the machine's :class:`ZTilt`. Matching the pivots to the
        Z motors needs the axes, so that check is the generator's."""
        z_tilt = ZTilt(
            z_positions=self._xy_list(section_name, section, "z_positions"),
            points=self._xy_list(section_name, section, "points"),
        )
        for key, minimum in (("speed", 0.0), ("probe_speed", 0.0), ("max_adjust", 0.0)):
            value = self._optional_float(section_name, section, key)
            if value is not None:
                if value <= minimum:
                    raise InvalidValueError(section_name, key, f"{value:g}", "a number above 0")
                setattr(z_tilt, key, value)
        for key in ("horizontal_move_z", "retry_tolerance"):
            value = self._optional_float(section_name, section, key)
            if value is not None:
                if value < 0:
                    raise InvalidValueError(section_name, key, f"{value:g}", "0 or above")
                setattr(z_tilt, key, value)
        retries = self._optional_int(section_name, section, "retries")
        if retries is not None:
            if retries < 0:
                raise InvalidValueError(section_name, "retries", str(retries), "0 or above")
            z_tilt.retries = retries
        if len(z_tilt.points) < 2:
            raise InvalidValueError(section_name, "points", str(len(z_tilt.points)), "at least two probe points")
        return z_tilt

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_homing_override(
        self,
        section_name: str,
        section: configparser.SectionProxy,
    ) -> HomingOverride:
        """Build the machine's :class:`HomingOverride`: ``gcode`` is the
        routine (comment lines and blanks dropped, each ``G28`` line
        checked), ``axes`` the axis letters whose home button runs it —
        empty here means "every axis", resolved once the axes are known."""
        gcode = self._ngc_lines(section, "gcode")
        if gcode is None:
            raise MissingRequiredKeywordError(section_name, "gcode")
        try:
            parse_homing_routine(gcode)
        except HomingRoutineError as exc:
            raise InvalidValueError(section_name, "gcode", exc.line.strip(), exc.reason) from exc
        axes_raw = (self._optional_string(section, "axes") or "").replace(",", "").replace(" ", "")
        if axes_raw and not set(axes_raw.upper()) <= set(AXIS_LETTERS):
            raise InvalidValueError(section_name, "axes", axes_raw, f"axis letters ({AXIS_LETTERS.lower()})")
        return HomingOverride(gcode=gcode, axes="".join(dict.fromkeys(axes_raw.lower())))

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_input_shaper(self, section_name: str, section: configparser.SectionProxy) -> InputShaper:
        shaper = InputShaper()
        common = (self._optional_string(section, "shaper_type") or "mzv").lower()
        for axis in ("x", "y"):
            kind = (self._optional_string(section, f"shaper_type_{axis}") or common).lower()
            if kind not in self._SHAPER_TYPES:
                raise InvalidValueError(section_name, f"shaper_type_{axis}", kind, " / ".join(self._SHAPER_TYPES))
            setattr(shaper, f"type_{axis}", kind)
            setattr(shaper, f"freq_{axis}", self._non_negative(section_name, section, f"shaper_freq_{axis}", 0.0))
            damping = self._non_negative(section_name, section, f"damping_ratio_{axis}", 0.1)
            if damping >= 1.0:
                raise InvalidValueError(section_name, f"damping_ratio_{axis}", str(damping), "below 1")
            setattr(shaper, f"damping_{axis}", damping)
        return shaper

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_skew(self, section_name: str, section: configparser.SectionProxy) -> float:
        """``xy_skew_factor``, or computed from the diagonals ``xy_ac``,
        ``xy_bd`` and the side ``xy_ad`` (Klipper's calc_skew_factor)."""
        from core.skew import skew_factor

        factor = self._optional_float(section_name, section, "xy_skew_factor")
        lengths = [self._optional_float(section_name, section, k) for k in ("xy_ac", "xy_bd", "xy_ad")]
        if factor is not None:
            return factor
        if all(v is not None for v in lengths):
            try:
                return skew_factor(*lengths)
            except ValueError as exc:
                raise InvalidValueError(section_name, "xy_ac", str(lengths[0]), str(exc)) from exc
        if any(v is not None for v in lengths):
            raise InvalidValueError(section_name, "xy_ad", "", "all three of xy_ac, xy_bd, xy_ad")
        return 0.0

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_adxl345(self, section_name: str, section: configparser.SectionProxy) -> Adxl345:
        adxl = Adxl345()
        adxl.spi_device = self._optional_string(section, "spi_device") or adxl.spi_device
        adxl.axes_map = (self._optional_string(section, "axes_map") or adxl.axes_map).replace(" ", "").lower()
        parts = adxl.axes_map.split(",")
        if len(parts) != 3 or sorted(p.lstrip("-") for p in parts) != ["x", "y", "z"]:
            raise InvalidValueError(section_name, "axes_map", adxl.axes_map, "x, y, z in some order, '-' for reversed")
        for key in ("spi_speed", "rate"):
            value = self._optional_int(section_name, section, key)
            if value is not None:
                setattr(adxl, key, value)
        for key in ("accel_per_hz", "min_freq", "max_freq", "hz_per_sec"):
            setattr(adxl, key, self._non_negative(section_name, section, key, getattr(adxl, key)))
        adxl.cs_pin = self._optional_string(section, "cs_pin")
        adxl.sclk_pin = self._optional_string(section, "spi_software_sclk_pin")
        adxl.mosi_pin = self._optional_string(section, "spi_software_mosi_pin")
        adxl.miso_pin = self._optional_string(section, "spi_software_miso_pin")
        rates = NODE_ADXL_RATES if adxl.cs_pin else HOST_ADXL_RATES
        if adxl.rate not in rates:
            raise InvalidValueError(section_name, "rate", str(adxl.rate), ", ".join(str(r) for r in rates))
        return adxl

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_float_section(self, section_name: str, section: configparser.SectionProxy, target: Any) -> Any:
        """Fill ``target``'s fields from same-named number keys; a length or
        speed must not be negative."""
        for f in dataclasses.fields(target):
            value = self._optional_float(section_name, section, f.name)
            if value is None:
                continue
            if value < 0 and f.name not in ("park_x", "park_y"):
                raise InvalidValueError(section_name, f.name, str(value), "a number not below 0")
            setattr(target, f.name, value)
        return target

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_ace(self, section_name: str, section: configparser.SectionProxy) -> Ace:
        """``[ace]``: the strings, then every number (see :class:`Ace`)."""
        ace = Ace(toolhead_sensor=self._required_string(section_name, section, "toolhead_sensor"))
        ace.hub_sensor = self._optional_string(section, "hub_sensor")
        ace.serial = self._optional_string(section, "serial") or ace.serial
        for f in dataclasses.fields(ace):
            if f.name in ("toolhead_sensor", "hub_sensor", "serial"):
                continue
            value = self._optional_float(section_name, section, f.name)
            if value is None:
                continue
            if f.name in self._ACE_POSITIVE and value <= 0:
                raise InvalidValueError(section_name, f.name, str(value), "a number above 0")
            if f.name not in self._ACE_SIGNED and value < 0:
                raise InvalidValueError(section_name, f.name, str(value), "a number not below 0")
            setattr(ace, f.name, value)
        cutter = [ace.cutter_start_x, ace.cutter_start_y, ace.cutter_end_x, ace.cutter_end_y]
        if any(v is not None for v in cutter) and any(v is None for v in cutter):
            raise InvalidValueError(section_name, "cutter_start_x", "incomplete",
                                    "all four of cutter_start_x / _y and cutter_end_x / _y, or none")
        if ace.approach_length >= ace.bowden_length:
            raise InvalidValueError(section_name, "approach_length", str(ace.approach_length),
                                    "shorter than bowden_length")
        return ace

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_ams(self, section_name: str, section: configparser.SectionProxy) -> Ace:
        """``[ams]``: every ``[ace]`` key (the same tool change), the link
        and the motion; the slots come from ``[ams_slot <n>]`` (:meth:`_finish_ams`)."""
        from models.machineconfig.KlipperModels import AMS_DEFAULT_SERIAL

        ace = self._parse_ace(section_name, section)
        if self._optional_string(section, "serial") is None:
            ace.serial = AMS_DEFAULT_SERIAL
        unit = AmsUnit()
        baud = self._optional_int(section_name, section, "baud")
        if baud is not None:
            if baud <= 0:
                raise InvalidValueError(section_name, "baud", str(baud), "a baud rate above 0")
            unit.baud = baud
        accel = self._optional_float(section_name, section, "accel")
        if accel is not None:
            if accel < 0:
                raise InvalidValueError(section_name, "accel", str(accel), "a number not below 0 (0: no ramp)")
            unit.accel = accel
        unit.enable_input = self._ams_pin(section_name, "enable_input", self._optional_string(section, "enable_input"))
        unit.enable_output = self._optional_string(section, "enable_output")
        if unit.enable_output is not None and unit.enable_input is None:
            raise InvalidValueError(section_name, "enable_output", unit.enable_output,
                                    "enable_input too: the AMS node pin the wire goes to")
        unit.buffer_sensor = self._ams_pin(section_name, "buffer_sensor", self._optional_string(section, "buffer_sensor"))
        unit.buffer_input = self._ams_pin(section_name, "buffer_input", self._optional_string(section, "buffer_input"))
        if unit.buffer_sensor is not None and unit.buffer_input is not None:
            raise InvalidValueError(section_name, "buffer_input", unit.buffer_input,
                                    "buffer_sensor (analog) or buffer_input (digital), not both")
        if unit.buffer_sensor is not None and unit.buffer_sensor[0] in "!^~":
            raise InvalidValueError(section_name, "buffer_sensor", unit.buffer_sensor,
                                    "a plain pin with an ADC (an analog input is not inverted or pulled; "
                                    "buffer_neutral / buffer_tension set its direction)")
        for key in ("buffer_neutral", "buffer_tension"):
            value = self._optional_float(section_name, section, key)
            if value is not None:
                if not 0 <= value <= 1:
                    raise InvalidValueError(section_name, key, str(value), "a reading from 0 to 1")
                setattr(unit, key, value)
        if abs(unit.buffer_tension - unit.buffer_neutral) < 0.02:
            raise InvalidValueError(section_name, "buffer_tension", str(unit.buffer_tension),
                                    "a reading clearly apart from buffer_neutral (calibrate both ends)")
        speed = self._optional_float(section_name, section, "buffer_speed")
        if speed is not None:
            if speed <= 0:
                raise InvalidValueError(section_name, "buffer_speed", str(speed), "mm/s above 0")
            unit.buffer_speed = speed
        limit = self._optional_float(section_name, section, "buffer_limit")
        if limit is not None:
            if limit < 0:
                raise InvalidValueError(section_name, "buffer_limit", str(limit), "mm from 0 (0: no limit)")
            unit.buffer_limit = limit
        ace.ams = unit
        # the shared enable pin, kept for the slots that name none
        self._ams_enable = self._ams_pin(section_name, "enable_pin", self._optional_string(section, "enable_pin"))
        return ace

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    @staticmethod
    def _ams_pin(section_name: str, key: str, value: str | None) -> str | None:
        """An AMS node pin, normalised (``!^PA5`` -> ``!^PA_5``)."""
        if value is None:
            return None
        match = _AMS_PIN.fullmatch(value.strip())
        if match is None or int(match.group("num")) > 15:
            raise InvalidValueError(section_name, key, value,
                                    "a pin of the AMS node like PB_4 (! inverts, ^ pull-up, ~ pull-down)")
        mods = match.group("mods")
        if "^" in mods and "~" in mods:
            raise InvalidValueError(section_name, key, value, "pull-up (^) or pull-down (~), not both")
        return f"{mods}P{match.group('port')}_{int(match.group('num'))}"

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_ams_slot(self, section_name: str, index: str, section: configparser.SectionProxy) -> AmsSlot:
        slot = AmsSlot(index=int(index))
        for key in ("step_pin", "dir_pin"):
            pin = self._ams_pin(section_name, key, self._required_string(section_name, section, key))
            if key == "step_pin" and pin and pin[0] in "!^~":
                raise InvalidValueError(section_name, key, pin, "a plain pin (a step pin is not inverted or pulled)")
            setattr(slot, key, pin)
        slot.enable_pin = self._ams_pin(section_name, "enable_pin", self._optional_string(section, "enable_pin"))
        slot.sensor_pin = self._ams_pin(section_name, "sensor_pin", self._optional_string(section, "sensor_pin"))
        distance = self._optional_float(section_name, section, "rotation_distance")
        if distance is not None:
            if distance <= 0:
                raise InvalidValueError(section_name, "rotation_distance", str(distance), "mm per motor turn, above 0")
            slot.rotation_distance = distance
        for key in ("microsteps", "full_steps_per_rotation"):
            value = self._optional_int(section_name, section, key)
            if value is not None:
                if value <= 0:
                    raise InvalidValueError(section_name, key, str(value), "a whole number above 0")
                setattr(slot, key, value)
        return slot

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _finish_ams(self, graph: Any, slots: list[tuple[str, AmsSlot]], sections: list[str]) -> None:
        """After every section: ``[ace]`` or ``[ams]`` (not both), the
        ``[ams_slot <n>]`` numbered 0 ... n-1, the pins used once (motors may
        share an enable pin), every speed within the node's step rate."""
        from models.machineconfig.KlipperModels import AMS_MAX_SLOTS

        if "ace" in sections and "ams" in sections:
            raise InvalidValueError("ams", "section", "[ace] and [ams]",
                                    "one filament unit per machine: [ace] or [ams]")
        ace = graph.ace
        unit = ace.ams if ace is not None else None
        if unit is None:
            if slots:
                raise InvalidValueError(slots[0][0], "section", slots[0][0], "an [ams] section with it")
            return
        if not slots:
            raise InvalidValueError("ams", "section", "no slot", "at least one [ams_slot 0] section")
        ordered = sorted(slots, key=lambda item: item[1].index)
        indexes = [s.index for _, s in ordered]
        if indexes != list(range(len(indexes))) or len(indexes) > AMS_MAX_SLOTS:
            raise InvalidValueError(ordered[-1][0], "section", ", ".join(map(str, indexes)),
                                    f"slots numbered 0 ... {AMS_MAX_SLOTS - 1} without a gap")
        enable = getattr(self, "_ams_enable", None)
        used: dict[str, str] = {}
        enables: dict[str, str] = {}
        fastest = max(ace.feed_speed, ace.retract_speed, ace.approach_speed,
                      unit.buffer_speed if unit.has_buffer else 0.0)
        for key in ("enable_input", "buffer_sensor", "buffer_input"):
            pin = getattr(unit, key)
            if pin is not None:
                bare = pin.lstrip("!^~")
                if bare in used:
                    raise InvalidValueError("ams", key, pin, f"a pin not used already ({used[bare]})")
                used[bare] = f"[ams] {key}"
        for section_name, slot in ordered:
            if slot.enable_pin is None:
                slot.enable_pin = enable
            for key in ("step_pin", "dir_pin", "sensor_pin"):
                pin = getattr(slot, key)
                if pin is None:
                    continue
                bare = pin.lstrip("!^~")
                if bare in used or bare in enables:
                    raise InvalidValueError(section_name, key, pin, f"a pin not used already ({used.get(bare) or enables[bare]})")
                used[bare] = f"{section_name} {key}"
            if slot.enable_pin is not None:
                bare = slot.enable_pin.lstrip("!^~")
                if bare in used:
                    raise InvalidValueError(section_name, "enable_pin", slot.enable_pin,
                                            f"a pin not used already ({used[bare]})")
                enables[bare] = f"{section_name} enable_pin"
            rate = fastest * slot.steps_per_mm
            if rate > AMS_MAX_STEP_RATE:
                raise InvalidValueError(section_name, "microsteps", str(slot.microsteps),
                                        f"fewer steps: {fastest:g} mm/s is {rate:.0f} steps/s, the node makes "
                                        f"{AMS_MAX_STEP_RATE:.0f} at most")
        unit.slots = [slot for _, slot in ordered]

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_safe_z_home(self, section_name: str, section: configparser.SectionProxy) -> SafeZHome:
        """``home_xy_position: X, Y`` (required, the nozzle), ``speed`` /
        ``z_hop_speed`` above 0, ``z_hop`` from 0."""
        raw = self._optional_string(section, "home_xy_position")
        if raw is None:
            raise InvalidValueError(section_name, "home_xy_position", "", "'X, Y' (required)")
        parts = [p.strip() for p in raw.split(",")]
        try:
            if len(parts) != 2:
                raise ValueError
            position = (float(parts[0]), float(parts[1]))
        except ValueError:
            raise InvalidValueError(section_name, "home_xy_position", raw, "'X, Y'") from None
        home = SafeZHome(home_xy_position=position)
        for key in ("speed", "z_hop_speed"):
            value = self._optional_float(section_name, section, key)
            if value is not None:
                if value <= 0:
                    raise InvalidValueError(section_name, key, str(value), "above 0")
                setattr(home, key, value)
        home.z_hop = self._non_negative(section_name, section, "z_hop", home.z_hop)
        return home

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_bed_mesh(
        self,
        section_name: str,
        section: configparser.SectionProxy,
    ) -> BedMesh:
        """Build the machine's :class:`BedMesh`.

        ``probe_count`` is ``X, Y`` or a single value for both axes
        (Klipper's own syntax), at least 3 points per axis; default
        ``3, 3``.
        """
        raw = self._optional_string(section, "probe_count")
        if raw is None:
            return self._bed_mesh_probing(section_name, section, BedMesh())
        parts = [p.strip() for p in raw.split(",")]
        try:
            counts = [int(p) for p in parts]
        except ValueError:
            counts = []
        if len(counts) == 1:
            counts *= 2
        if len(counts) != 2 or min(counts) < 3:
            raise InvalidValueError(
                section_name, "probe_count", raw, "'X, Y' (or one value), each at least 3"
            )
        return self._bed_mesh_probing(section_name, section, BedMesh(probe_count=(counts[0], counts[1])))

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _bed_mesh_probing(self, section_name: str, section: configparser.SectionProxy, mesh: BedMesh) -> BedMesh:
        """Klipper's probing keys: ``mesh_min`` / ``mesh_max`` /
        ``zero_reference_position`` as ``X, Y``, speeds above 0."""
        for key in ("mesh_min", "mesh_max", "zero_reference_position"):
            raw = self._optional_string(section, key)
            if raw is None:
                continue
            parts = [p.strip() for p in raw.split(",")]
            try:
                if len(parts) != 2:
                    raise ValueError
                setattr(mesh, key, (float(parts[0]), float(parts[1])))
            except ValueError:
                raise InvalidValueError(section_name, key, raw, "'X, Y'") from None
        if mesh.mesh_min and mesh.mesh_max and not (
            mesh.mesh_min[0] < mesh.mesh_max[0] and mesh.mesh_min[1] < mesh.mesh_max[1]
        ):
            raise InvalidValueError(section_name, "mesh_max", str(mesh.mesh_max), "above mesh_min on X and Y")
        mesh.adaptive_margin = self._non_negative(section_name, section, "adaptive_margin", mesh.adaptive_margin)
        mesh.adaptive = bool(self._strict_bool(section_name, section, "adaptive"))
        for key in ("speed", "probe_speed"):
            value = self._optional_float(section_name, section, key)
            if value is not None:
                if value <= 0:
                    raise InvalidValueError(section_name, key, f"{value:g}", "a number above 0")
                setattr(mesh, key, value)
        value = self._optional_float(section_name, section, "horizontal_move_z")
        if value is not None:
            if value < 0:
                raise InvalidValueError(section_name, "horizontal_move_z", f"{value:g}", "0 or above")
            mesh.horizontal_move_z = value
        return mesh

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_probe(
        self,
        section_name: str,
        section: configparser.SectionProxy,
    ) -> Probe:
        """Build the machine's single :class:`Probe`.

        One optional pin — an empty ``[probe]`` block (no keys at
        all) is valid and produces ``Probe(pin=None)``, same leniency
        as every other component.
        """
        z_offset = self._optional_float(section_name, section, "z_offset")
        second_speed = self._optional_float(section_name, section, "second_speed")
        second_retract = self._optional_float(section_name, section, "second_retract")
        if second_speed is not None and second_speed < 0:
            raise InvalidValueError(section_name, "second_speed", str(second_speed), "0 (one pass) or above")
        if second_retract is not None and second_retract <= 0:
            raise InvalidValueError(section_name, "second_retract", str(second_retract), "a number above 0")
        return Probe(
            pin=self._optional_string(section, "pin"),
            x_offset=self._optional_float(section_name, section, "x_offset") or 0.0,
            y_offset=self._optional_float(section_name, section, "y_offset") or 0.0,
            z_offset=z_offset,
            second_speed=second_speed,
            second_retract=second_retract,
        )
