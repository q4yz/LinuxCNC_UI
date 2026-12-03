"""Strict parser that builds a linked machine-configuration object graph."""

from __future__ import annotations

import configparser
import logging
import re
from io import StringIO
from pathlib import Path
from typing import Any

from models.machineconfig import (
    Adxl345,
    BedMesh,
    SafeZHome,
    Ace,
    FilamentChange,
    FirmwareRetraction,
    InputShaper,
    EndstopSwitch,
    Estop,
    Extruder,
    Fan,
    Heater,
    HeaterFan,
    HomingOverride,
    Neopixel,
    ZTilt,
    InputPin,
    MachineConfigGraph,
    MCU,
    OutputPin,
    Printer,
    Probe,
    SpindleAnalog,
    SpindleDigital,
    Stepper,
    TemperatureSensorConfig,
    TMC2209,
    ToolLengthSensor,
)
from core.homing_routine import AXIS_LETTERS, HomingRoutineError, parse_homing_routine
from machineconfig_schema import (
    ALLOWED_CONNECTION_TYPES,
    EXTRUDER_KEYS,
    FAN_IGNORED_KEYS,
    HEATER_KEYS,
    PRINTER_IGNORED_KEYS,
    REMORA_CAN_HUB_KEYS,
    REMORA_CAN_NODE_KEYS,
    REMORA_SPI_HOST_KEYS,
    SectionKind,
    schema_for_section,
)

logger = logging.getLogger("backend.MachineConfigParser")


class ConfigValidationError(ValueError):
    """Base class for actionable machine-configuration errors.

    Each subclass carries a :attr:`kind` discriminator (used by the
    HTTP layer to populate the structured error response) and a
    :meth:`to_dict` serializer that the FastAPI exception handler
    forwards verbatim to the frontend toast channel.
    """

    #: Stable error discriminator. Subclasses MUST override.
    kind: str = "config_validation_error"

    #: Optional source line. Default ``None`` — configparser does not
    #: expose line numbers for value-level errors in this version, but
    #: the slot is reserved so a future tokenizer upgrade can populate
    #: it without changing the response shape.
    line: int | None = None

    #: Affected section name (where applicable). ``None`` when the
    #: error is global (e.g. an unsupported top-level section).
    section: str | None = None

    #: Affected key within ``section`` (where applicable). ``None``
    #: when the error spans the whole section.
    key: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return the structured representation the HTTP layer ships.

        The shape is the contract surface for the frontend toast
        channel (see issue #99). Adding a field here is safe; removing
        or renaming a field is a breaking change.
        """

        return {
            "section": self.section,
            "key": self.key,
            "line": self.line,
            "message": str(self),
            "kind": self.kind,
        }


class UndefinedKeywordError(ConfigValidationError):
    """Raised as soon as a section contains a key outside its schema."""

    kind = "undefined_keyword"

    def __init__(self, section: str, key: str, line: int | None = None) -> None:
        self.section = section
        self.key = key
        self.line = line
        super().__init__(f"Undefined keyword '{key}' in section [{section}]")


class UnsupportedSectionError(ConfigValidationError):
    """Raised when a profile declares a section the pipeline cannot model."""

    kind = "unsupported_section"

    def __init__(self, section: str, line: int | None = None) -> None:
        self.section = section
        self.line = line
        super().__init__(f"Unsupported configuration section [{section}]")


class MissingRequiredKeywordError(ConfigValidationError):
    """Raised when graph construction requires an absent or empty key.

    The ``key`` argument is either a single keyword (string) or a
    list of keywords that are all missing together. The list form
    is used when one validation pass detects multiple missing keys
    (e.g. the heater-field validator that requires
    ``heater_pin`` + ``sensor_pin`` + ``control``).
    """

    kind = "missing_required_keyword"

    def __init__(self, section: str, key: str | list[str], line: int | None = None) -> None:
        self.section = section
        self.key = key
        self.line = line
        if isinstance(key, list):
            joined = ", ".join(key)
            super().__init__(
                f"Missing required keyword(s) '{joined}' in section [{section}]"
            )
        else:
            super().__init__(f"Missing required keyword '{key}' in section [{section}]")


class InvalidValueError(ConfigValidationError):
    """Raised when a listed keyword has a value of the wrong type or domain."""

    kind = "invalid_value"

    def __init__(
        self,
        section: str,
        key: str,
        value: str,
        expected: str,
        line: int | None = None,
    ) -> None:
        self.section = section
        self.key = key
        self.value = value
        self.expected = expected
        self.line = line
        super().__init__(
            f"Invalid value '{value}' for '{key}' in section [{section}]; "
            f"expected {expected}"
        )


class UnknownStepperError(ConfigValidationError):
    """Raised when an endstop switch cannot link to its requested stepper."""

    kind = "unknown_stepper"

    def __init__(self, section: str, target: str, line: int | None = None) -> None:
        self.section = section
        self.key = target
        self.target = target
        self.line = line
        super().__init__(
            f"Section [{section}] references unknown stepper '{target}'"
        )


class MultipleExtrudersError(ConfigValidationError):
    """Raised when more than one bare ``[extruder]`` section is declared."""

    kind = "multiple_extruders"

    def __init__(self, sections: list[str]) -> None:
        self.sections = sections
        joined = ", ".join(f"[{name}]" for name in sections)
        super().__init__(
            f"At most one bare [extruder] section is allowed; "
            f"found multiple: {joined}. Use named extruders "
            f"([extruder my_name]) or numbered extruders ([extruder1]) "
            f"for additional tools."
        )


class DuplicateHeaterError(ConfigValidationError):
    """Raised when two sections resolve to the same canonical heater name."""

    kind = "duplicate_heater"

    def __init__(self, section_a: str, section_b: str, name: str) -> None:
        self.section_a = section_a
        self.section_b = section_b
        self.name = name
        super().__init__(
            f"Sections [{section_a}] and [{section_b}] both compile to "
            f"the same heater name '{name}'. The numbered and spaced "
            f"extruder forms are equivalent — pick one."
        )


class DuplicateFanError(ConfigValidationError):
    """Raised when two fan sections resolve to the same canonical id."""

    kind = "duplicate_fan"

    def __init__(self, section_a: str, section_b: str, name: str) -> None:
        self.section_a = section_a
        self.section_b = section_b
        self.name = name
        super().__init__(
            f"Sections [{section_a}] and [{section_b}] both compile to "
            f"the same fan name '{name}'."
        )


class DuplicateTemperatureSensorError(ConfigValidationError):
    """Raised when a ``[temperature_sensor NAME]`` reuses the id of a
    heater's own sensor (``[heater_bed]`` reads sensor ``bed``)."""

    kind = "duplicate_temperature_sensor"

    def __init__(self, section_a: str, section_b: str, name: str) -> None:
        self.section_a = section_a
        self.section_b = section_b
        self.name = name
        super().__init__(
            f"Sections [{section_a}] and [{section_b}] both compile to "
            f"the same temperature sensor '{name}' — rename the "
            f"[temperature_sensor] section."
        )


class DuplicateSpindleError(ConfigValidationError):
    """Raised when two digital-spindle sections resolve to the same canonical id.

    Mirrors :class:`DuplicateFanError`. Two sections like ``[spindle]``
    and ``[spindle ]`` (or ``[spindle test]`` and ``[spindle test]``)
    would both resolve to the same id; the parser rejects that so
    downstream tool records do not collide.
    """

    kind = "duplicate_spindle"

    def __init__(self, section_a: str, section_b: str, name: str) -> None:
        self.section_a = section_a
        self.section_b = section_b
        self.name = name
        super().__init__(
            f"Sections [{section_a}] and [{section_b}] both compile to "
            f"the same spindle id '{name}'."
        )


class DuplicateStepperPinError(ConfigValidationError):
    """Raised when two distinct stepper sections share a physical pin.

    Two axes cannot drive the same physical pin — LinuxCNC's HAL
    would silently override the second assignment and the operator
    would see one motor hold position while the other runs away.
    Catching it at compile time is the contract the issue imposes.
    """

    kind = "duplicate_stepper_pin"

    def __init__(
        self,
        section: str,
        pin_key: str,
        pin: str,
        axes: list[str],
        line: int | None = None,
    ) -> None:
        # ``section`` is the section the duplicate was found in; the
        # first axis that claimed the pin is reported in ``axes[0]``.
        # ``pin_key`` is the schema key the conflict lives under
        # (e.g. ``step_pin``, ``dir_pin``, ``enable_pin``,
        # ``endstop_pin``).
        self.section = section
        self.key = pin_key
        self.pin_key = pin_key
        self.pin = pin
        self.axes = list(axes)
        self.line = line
        axes_label = "axes" if len(axes) > 2 else "axes"
        super().__init__(
            f"Duplicate stepper pin '{pin}' on '{pin_key}' between "
            f"{axes_label} {', '.join(repr(axis) for axis in axes)}"
        )


class InvalidConnectionError(ConfigValidationError):
    """Raised when an MCU's ``connection`` keyword is not in the enum."""

    kind = "invalid_connection"

    def __init__(
        self,
        section: str,
        value: str,
        allowed: frozenset[str] | list[str] | tuple[str, ...],
    ) -> None:
        self.section = section
        self.key = "connection"
        self.value = value
        self.allowed = sorted(allowed)
        super().__init__(
            f"Invalid value '{value}' for 'connection' in section "
            f"[{section}]; expected one of {self.allowed}"
        )


class UndefinedMcuError(ConfigValidationError):
    """Raised when a pin reference names an MCU that wasn't declared.

    Klipper multi-MCU syntax lets a stepper / heater / fan / endstop
    pin be prefixed with the target MCU's name (``a:PF13``). The
    parser enforces that the prefix matches a section actually
    declared in the same profile, because a typo would otherwise
    silently route a pin onto a board that wasn't built.

    The diagnostic names both the missing MCU and the section /
    keyword the orphan pin lives under so the operator can locate
    it in the editor.
    """

    kind = "undefined_mcu"

    def __init__(
        self,
        section: str,
        key: str,
        mcu_name: str,
        declared: list[str] | tuple[str, ...],
    ) -> None:
        self.section = section
        self.key = key
        self.mcu_name = mcu_name
        self.declared = list(declared)
        super().__init__(
            f"Section [{section}] references unknown MCU '{mcu_name}' "
            f"in '{key}'. Declared MCUs: {self.declared}"
        )


class DuplicateMcuSectionError(ConfigValidationError):
    """Raised when two sections resolve to the same MCU object name.

    The schema regex guarantees one section per name; two distinct
    sections like ``[mcu]`` and ``[mcu mcu]`` would both resolve to
    ``"mcu"``. The parser rejects that with the diagnostic naming
    the two source section headers so the operator can rename one.
    """

    kind = "duplicate_mcu"

    def __init__(self, section_a: str, section_b: str, name: str) -> None:
        self.section_a = section_a
        self.section_b = section_b
        self.name = name
        super().__init__(
            f"Sections [{section_a}] and [{section_b}] both declare "
            f"MCU '{name}'. Rename one."
        )


class MissingEstopSectionError(ConfigValidationError):
    """Raised when a machine has no ``[estop]`` section.

    Every machine configuration must declare exactly one — physical
    ``fault_pin``/``out_pin`` are independently optional (an empty
    ``[estop]`` block is valid, for a UI-only trigger), but the
    section itself is not. Declaring it twice is already rejected for
    free by :mod:`configparser`'s own strict duplicate-section check
    (``[estop]`` has no named-instance form, unlike ``[heater_*]`` or
    ``[spindle *]``), so only the "at least one" half needs a
    dedicated error here.

    Raised by :func:`services.machineconfig.hardware_json_generator.
    build_hardware_json`, not by :class:`MachineConfigParser` itself —
    see that module's docstring for why the enforcement boundary sits
    at "assemble the complete, deployable machine" rather than
    "parsed this one section", the same layer :class:`MachineValidator`
    already uses for the machine-wide ``E_NO_MCU`` rule.
    """

    kind = "missing_estop_section"

    def __init__(self) -> None:
        super().__init__(
            "Every machine configuration must declare exactly one "
            "[estop] section (physical fault_pin/out_pin are optional "
            "— an empty [estop] block is valid for a UI-only trigger)."
        )


class MalformedConfigError(ConfigValidationError):
    """Raised when the source text violates INI syntax itself.

    ``configparser.Error`` subclasses (duplicate key, duplicate
    section, a line with no ``key: value`` separator) are not
    :class:`ValueError` s, so without this wrapper they escape every
    HTTP-layer handler and surface as a raw 500 instead of the
    structured 400 envelope the frontend toast channel reads.
    """

    kind = "malformed_config"

    def __init__(
        self,
        message: str,
        section: str | None = None,
        key: str | None = None,
        line: int | None = None,
    ) -> None:
        self.section = section
        self.key = key
        self.line = line
        super().__init__(message)


def _wrap_configparser_error(exc: configparser.Error) -> MalformedConfigError:
    """Map a raw :class:`configparser.Error` onto the toast envelope.

    configparser attaches ``section`` / ``option`` / ``lineno`` to
    whichever subclass it raised; ``getattr`` with defaults keeps one
    code path for all of them instead of an isinstance chain.
    """

    section = getattr(exc, "section", None)
    key = getattr(exc, "option", None)
    line = getattr(exc, "lineno", None)
    return MalformedConfigError(str(exc), section=section, key=key, line=line)


#: Pin-string modifier characters (`.agent/component/README.md` § 1):
#: invert, pull-up, pull-down. They may sit before the whole string
#: or directly after the ``<mcu>:`` prefix, in any combination.
_PIN_MODIFIERS = frozenset("!^~")

#: ``[mcu] board`` names of LPC1768 / LPC1769 boards (Remora's LPC
#: firmware targets; every other Remora board is an STM32): the BTT SKR
#: v1.1 - v1.4 / v1.4 Turbo, MKS SBASE / SGEN L, Smoothieboard, Re-ARM,
#: Azteeg X5. Matched case-insensitively anywhere in the name, as Remora's
#: own config.txt writes it ("BIGTREETECH SKR v1.3 & v1.4", "MKS SBASE v1.3").
_LPC_BOARD = re.compile(
    r"\bSKR\s*V?1\.[1-4]\b|\bSBASE\b|\bSGEN[\s_-]*L\b|SMOOTHIE|\bRE[\s_-]?ARM\b|\bAZTEEG\b|\bLPC\s*17\d\d\b",
    re.IGNORECASE,
)


def chip_for_board(board: str | None) -> str | None:
    """``"lpc17xx"`` for an LPC1768 / LPC1769 board name, else ``None``
    (STM32, the default): the Remora router loads ``remora_lpc`` instead
    of ``remora-spi`` and skips the SD-card config sync for it."""
    return "lpc17xx" if board and _LPC_BOARD.search(board) else None


def split_pin(pin: str | None) -> tuple[str | None, str | None]:
    """Split a Klipper multi-MCU pin reference into ``(mcu_name, raw)``.

    Klipper syntax lets a pin be qualified with an MCU prefix::

        step_pin: PF13            -> (None, 'PF13')
        step_pin: a:PF13          -> ('a', 'PF13')
        step_pin: !a:09           -> ('a', '09')   modifiers strip first
        step_pin: a:!09           -> ('a', '09')   ...or after the colon

    Modifiers are stripped from BOTH sides of the colon before the
    split, matching the documented grammar (README § 1: "strip
    modifiers first ... then split on the first ``:``") and the
    compile-side :meth:`PinStringMapper.from_string`, which accepts
    either spelling — accepting one but not the other would reject
    valid machines (hand-written configs use both).

    Returns ``(None, None)`` for a falsy input so callers can chain
    ``if pin is None`` checks without special-casing the empty
    string. The split is strictly on the *first* colon — subsequent
    colons are part of the raw pin (none of Klipper's standard pin
    formats contain a colon, but the convention keeps us future-safe).
    """

    def _strip_modifiers(text: str) -> str:
        return text.lstrip("".join(sorted(_PIN_MODIFIERS)))

    if pin is None:
        return (None, None)
    text = _strip_modifiers(pin.strip())
    if not text:
        return (None, None)
    if ":" not in text:
        return (None, text)
    mcu_part, _, rest = text.partition(":")
    mcu_part = _strip_modifiers(mcu_part.strip()) or None
    rest = _strip_modifiers(rest.strip()) or None
    return (mcu_part, rest)


# Heater-shaped sections ALL must carry these three physical fields.
# Stepper fields are optional for extruders (some toolheads declare
# them on a separate ``[stepper_*]`` section); the heater fields are
# what make the section a heater at all.
_HEATER_REQUIRED_KEYS = ("heater_pin", "sensor_pin", "control")
# When control is "pid", these three are also required.
#: ADXL345 output data rates: the node firmware's, the host driver's.
NODE_ADXL_RATES = (100, 200, 400, 800, 1600, 3200)
HOST_ADXL_RATES = (400, 800, 1600, 3200)
_PID_REQUIRED_KEYS = ("pid_Kp", "pid_Ki", "pid_Kd")


def derive_heater_name(section_name: str) -> str:
    """Return the canonical heater name for a Klipper section header.

    Examples:
        [extruder]               -> "extruder"
        [extruder 1]             -> "extruder_1"
        [extruder1]              -> "extruder_1"   (Klipper compatibility)
        [extruder hotend]        -> "extruder_hotend"
        [heater_bed]             -> "heater_bed"
        [heater_generic]         -> "heater_generic"
        [heater_generic chamber] -> "heater_generic_chamber"

    The ``[extruder<N>]`` form is accepted only for Klipper parser
    compatibility; downstream code sees only the normalised
    ``extruder_<N>`` form produced by this helper.
    """
    # Normalise [extruder<N>] -> [extruder <N>] so the split below
    # handles both forms identically. Only the extruder section kind
    # has this dual syntax in Klipper; heater_* sections do not.
    if section_name.startswith("extruder") and len(section_name) > len("extruder"):
        rest = section_name[len("extruder"):]
        if rest and rest[0].isdigit():
            section_name = f"extruder {rest}"

    parts = section_name.split(maxsplit=1)
    if len(parts) == 1:
        return section_name
    kind, instance = parts
    return f"{kind}_{instance.replace(' ', '_')}"


def derive_heater_sensor_id(heater_name: str) -> str:
    """The ``temperature_sensors[].id`` a heater's own sensor gets.

    ``extruder`` -> ``extruder``; ``heater_bed`` -> ``bed``;
    ``heater_generic_chamber`` -> ``generic_chamber``. Shared with
    ``hardware_json_generator`` so a ``[temperature_sensor NAME]`` can
    be checked against it before the two ever collide in hardware.json.
    """
    if heater_name.startswith("heater_"):
        return heater_name[len("heater_"):]
    return heater_name


#: A HAL pin or signal name, as ``sensor_type: hal`` takes it.
_HAL_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]*$")


def derive_fan_name(section_name: str) -> str:
    """Return the canonical fan id for a Klipper section header.

    Examples:
        [fan]                    -> "fan"
        [fan_generic]            -> "fan_generic"
        [fan_generic part_cooling] -> "fan_generic_part_cooling"

    Mirrors :func:`derive_heater_name` so the fan and heater id
    namespaces stay uniform (``[foo bar]`` -> ``"foo_bar"``).
    """
    parts = section_name.split(maxsplit=1)
    if len(parts) == 1:
        return section_name
    kind, instance = parts
    return f"{kind}_{instance.replace(' ', '_')}"


def derive_axis_letter(stepper_object_name: str) -> str:
    """Return the base axis letter for a ``[stepper_<name>]`` section.

    A profile with more than one motor on the same axis (e.g. a
    dual-motor gantry) declares the extra motor as ``[stepper_y1]``,
    ``[stepper_z2]``, etc. — the trailing digits mark it as "another
    motor on axis <letter>", mirroring Klipper's own dual-Z
    convention. Stripping them recovers the axis letter every motor
    on that axis shares (``AxisBuilder`` groups joints by this
    value); ``graph.steppers`` still keys each motor by its full,
    distinct section name (``"y"``, ``"y1"``, ...), so two motors on
    one axis never collide there.

    Examples:
        "x"  -> "x"
        "y1" -> "y"
        "z2" -> "z"
    """
    stripped = stepper_object_name.rstrip("0123456789")
    return stripped or stepper_object_name


def derive_spindle_name(section_name: str) -> str:
    """Return the canonical digital-spindle id for a Klipper section header.

    Examples:
        [spindle]            -> "spindle_digital"
        [spindle test]       -> "spindle_digital_test"
        [spindle mill_h]     -> "spindle_digital_mill_h"

    The bare ``[spindle]`` form maps to ``"spindle_digital"`` (not
    ``"spindle"``) so the canonical id is distinct from the section
    header — the runtime vocabulary uses ``"spindle_digital"`` as the
    ``type`` discriminator in ``hardware.json`` and operators never
    see a bare ``"spindle"`` id on the frontend.
    """
    parts = section_name.split(maxsplit=1)
    if len(parts) == 1:
        return "spindle_digital"
    kind, instance = parts
    return f"spindle_digital_{instance.replace(' ', '_')}"


class MachineConfigParser:
    """Parse a Klipper-style INI file into a strict dataclass graph.

    The source may be supplied at construction or to :meth:`parse`. Supplying
    it to :meth:`parse` makes one parser instance reusable without retaining
    any state from the previous profile.
    """

    def __init__(self, source_path: str | Path | None = None) -> None:
        self.source_path = Path(source_path) if source_path is not None else None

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

        for section_name in parser.sections():
            section_schema = schema_for_section(section_name)
            if section_schema is None:
                raise UnsupportedSectionError(section_name)

            section = parser[section_name]
            self._validate_keywords(section_name, section, section_schema.allowed_keys)

            if section_schema.kind is SectionKind.MCU:
                mcu = self._parse_mcu(section_name, section)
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
            elif section_schema.kind is SectionKind.ACE:
                graph.ace = self._parse_ace(section_name, section)
            elif section_schema.kind is SectionKind.OUTPUT_PIN:
                output_pin = self._parse_output_pin(section_name, section_schema.object_name, section)
                graph.output_pins[output_pin.name] = output_pin
            elif section_schema.kind is SectionKind.INPUT_PIN:
                input_pin = self._parse_input_pin(section_name, section_schema.object_name, section)
                graph.input_pins[input_pin.name] = input_pin
            elif section_schema.kind is SectionKind.TEMPERATURE_SENSOR:
                sensor = self._parse_temperature_sensor(section_name, section_schema.object_name, section)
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
        self._validate_all_pin_mcu_references(graph)
        self._validate_ace(graph)

        return graph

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

    @staticmethod
    def _ngc_lines(section: configparser.SectionProxy, key: str) -> str | None:
        if key not in section:
            return None
        lines = [line.strip() for line in section[key].splitlines()]
        return "\n".join(line for line in lines if line and not line.startswith(("#", ";"))) or None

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

    _SHAPER_TYPES = ("zv", "mzv", "zvd", "ei")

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

    def _parse_float_section(self, section_name: str, section: configparser.SectionProxy, target: Any) -> Any:
        """Fill ``target``'s fields from same-named number keys; a length or
        speed must not be negative."""
        import dataclasses

        for f in dataclasses.fields(target):
            value = self._optional_float(section_name, section, f.name)
            if value is None:
                continue
            if value < 0 and f.name not in ("park_x", "park_y"):
                raise InvalidValueError(section_name, f.name, str(value), "a number not below 0")
            setattr(target, f.name, value)
        return target

    #: [ace] keys that may be negative (machine coordinates).
    _ACE_SIGNED = frozenset({"park_x", "park_y", "cutter_start_x", "cutter_start_y", "cutter_end_x", "cutter_end_y"})
    #: [ace] keys that must be above 0 (speeds, lengths a move divides by).
    _ACE_POSITIVE = frozenset({
        "bowden_length", "feed_speed", "retract_speed", "approach_length", "approach_speed", "unload_length",
        "timeout", "cutter_speed", "load_speed", "purge_speed",
    })

    def _parse_ace(self, section_name: str, section: configparser.SectionProxy) -> Ace:
        """``[ace]``: the strings, then every number (see :class:`Ace`)."""
        import dataclasses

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

    @staticmethod
    def _validate_ace(graph: Any) -> None:
        """The [ace] sensors must be [input_pin] sections (they are read as
        ``webgui.<name>``)."""
        ace = graph.ace
        if ace is None:
            return
        for key in ("toolhead_sensor", "hub_sensor"):
            name = getattr(ace, key)
            if name and name not in graph.input_pins:
                raise InvalidValueError("ace", key, name, "the name of an [input_pin] section (the filament switch)")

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

    def _parse_mcu(
        self,
        section_name: str,
        section: configparser.SectionProxy,
    ) -> MCU:
        """Build an :class:`MCU` from an ``[mcu NAME]`` section.

        Only ``connection`` carries a default (``"remora-spi"``, the
        historical single-MCU flow). ``board`` is **never** autofilled:
        LinuxCNC HAL cares about protocols and device paths, not PCB
        names — an absent board stays ``None`` so ``hardware.json``
        doesn't carry a fabricated identity.

        The RS-485 serial trio (``baud_rate`` / ``node_id`` /
        ``parity``) is only accepted on a ``vfd_rs485`` (or legacy
        ``rs485``) MCU — anywhere else it's a typo, not a tuning knob.
        ``board_reset_pin`` is the mirror case: only accepted on a
        ``remora-spi``/``remora-eth`` MCU. The host side of an SPI link
        (``REMORA_SPI_HOST_KEYS``: ``SPI_freq``, ``reset_pin``, ...) only
        on ``remora-spi``, with ``SPI_freq`` / ``SPI_clk_div`` exclusive.
        """
        connection_raw = (
            self._optional_string(section, "connection") or "remora-spi"
        )
        if connection_raw not in ALLOWED_CONNECTION_TYPES:
            raise InvalidConnectionError(
                section_name, connection_raw, ALLOWED_CONNECTION_TYPES
            )
        serial_keys = ("baud_rate", "node_id", "parity")
        if connection_raw not in ("vfd_rs485", "rs485"):
            for key in serial_keys:
                if self._optional_string(section, key) is not None:
                    raise InvalidValueError(
                        section_name,
                        key,
                        section[key],
                        "unset — this keyword is only valid on a "
                        "'vfd_rs485' MCU section",
                    )
        if connection_raw not in ("remora-spi", "remora-eth"):
            if self._optional_string(section, "board_reset_pin") is not None:
                raise InvalidValueError(
                    section_name,
                    "board_reset_pin",
                    section["board_reset_pin"],
                    "unset — this keyword is only valid on a "
                    "'remora-spi'/'remora-eth' MCU section",
                )
        if connection_raw != "remora-spi":
            for key in sorted(REMORA_SPI_HOST_KEYS):
                if self._optional_string(section, key) is not None:
                    raise InvalidValueError(
                        section_name,
                        key,
                        section[key],
                        "unset — this keyword is only valid on a 'remora-spi' MCU section",
                    )
        for keys, allowed in ((REMORA_CAN_HUB_KEYS, "remora-spi"), (REMORA_CAN_NODE_KEYS, "remora-can")):
            if connection_raw == allowed:
                continue
            for key in sorted(keys):
                if self._optional_string(section, key) is not None:
                    raise InvalidValueError(
                        section_name, key, section[key],
                        f"unset — this keyword is only valid on a '{allowed}' MCU section",
                    )
        can = self._parse_can(section_name, section, connection_raw)
        if _option_present(section, "SPI_freq") and _option_present(section, "SPI_clk_div"):
            raise InvalidValueError(
                section_name,
                "SPI_clk_div",
                section["SPI_clk_div"],
                "unset when SPI_freq is declared — the two set the same SPI clock "
                "(SPI_freq in Hz, SPI_clk_div as a Raspberry Pi 3/4 divider)",
            )
        sync_config = self._optional_bool(section, "sync_config")
        if sync_config is None and _option_present(section, "sync_config"):
            raise InvalidValueError(section_name, "sync_config", section["sync_config"], "true or false")
        return MCU(
            connection=connection_raw,
            interface=self._optional_string(section, "interface"),
            board=self._optional_string(section, "board"),
            baud_rate=self._optional_int(section_name, section, "baud_rate"),
            node_id=self._optional_int(section_name, section, "node_id"),
            parity=self._parse_parity(section_name, section),
            board_reset_pin=self._optional_string(section, "board_reset_pin"),
            spi_freq=self._optional_int(section_name, section, "SPI_freq"),
            spi_clk_div=self._optional_int(section_name, section, "SPI_clk_div"),
            pru_base_freq=self._optional_int(section_name, section, "PRU_base_freq"),
            step_rate=self._step_rate(section_name, section, connection_raw),
            spi_cs_pin=self._optional_string(section, "spi_cs_pin"),
            spi_cs_chip=self._optional_string(section, "spi_cs_chip"),
            reset_pin=self._optional_string(section, "reset_pin"),
            reset_chip=self._optional_string(section, "reset_chip"),
            sync_config=sync_config,
            chip=chip_for_board(self._optional_string(section, "board")) if connection_raw == "remora-spi" else None,
            **can,
        )

    def _step_rate(self, section_name: str, section: configparser.SectionProxy, connection: str) -> int | None:
        """``step_rate``: the step rate (steps/s per motor) ``remora-spi``
        allows, apart from the firmware's base thread. Only for firmware
        that makes the steps on its step timer ("Step Generator":
        "Interrupt", up to 100 kHz per joint); the base thread itself keeps
        ``PRU_base_freq``."""
        rate = self._optional_int(section_name, section, "step_rate")
        if rate is None:
            return None
        if connection != "remora-spi":
            raise InvalidValueError(section_name, "step_rate", str(rate), "only on a remora-spi MCU")
        if not 10_000 <= rate <= 100_000:
            raise InvalidValueError(
                section_name, "step_rate", str(rate),
                "10000 to 100000 steps/s (the driver's lowest, the firmware step timer's highest)",
            )
        return rate

    def _parse_can(
        self,
        section_name: str,
        section: configparser.SectionProxy,
        connection: str,
    ) -> dict[str, Any]:
        """The CAN keys of a hub (``remora-spi``) or node (``remora-can``).

        Single-section checks only (UUID format, ranges); which hub a
        node belongs to and duplicate UUIDs / numbers are machine-wide —
        the validator's ``E_CAN_*`` rules.
        """
        if connection == "remora-spi":
            status_bit = self._optional_int(section_name, section, "can_status_bit")
            if status_bit is not None and not 0 <= status_bit <= 15:
                raise InvalidValueError(section_name, "can_status_bit", section["can_status_bit"], "an input bit 0 ... 15")
            return {
                "can_bitrate": self._optional_int(section_name, section, "can_bitrate"),
                "can_status_bit": status_bit,
            }
        if connection != "remora-can":
            return {}
        uuid = (self._optional_string(section, "canbus_uuid") or "").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{12}", uuid):
            raise InvalidValueError(
                section_name, "canbus_uuid", section.get("canbus_uuid", ""),
                "the node's 12-hex-digit UUID (printed on the hub's debug console)",
            )
        node = self._optional_int(section_name, section, "can_node")
        if node is not None and not 1 <= node <= 15:
            raise InvalidValueError(section_name, "can_node", section["can_node"], "a node number 1 ... 15")
        mandatory = self._optional_bool(section, "mandatory")
        if mandatory is None and _option_present(section, "mandatory"):
            raise InvalidValueError(section_name, "mandatory", section["mandatory"], "true or false")
        return {
            "canbus_uuid": uuid,
            "can_node": node,
            "can_hub": self._optional_string(section, "can_hub"),
            "mandatory": mandatory,
        }

    def _parse_parity(
        self,
        section_name: str,
        section: configparser.SectionProxy,
    ) -> str | None:
        """Normalise ``parity`` to vfdmod's ``none``/``even``/``odd``.

        Accepts the single-letter Modbus convention (``N``/``E``/``O``)
        case-insensitively so a datasheet value can be copied verbatim.
        """
        value = self._optional_string(section, "parity")
        if value is None:
            return None
        normalized = {"n": "none", "e": "even", "o": "odd"}.get(
            value.strip().lower(), value.strip().lower()
        )
        if normalized not in ("none", "even", "odd"):
            raise InvalidValueError(
                section_name, "parity", value, "one of 'none', 'even', 'odd' (or N/E/O)"
            )
        return normalized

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
                MachineConfigParser._validate_pin_mcu(
                    section_name, attr, pin, declared
                )
        for name, endstop in graph.endstop_switches.items():
            MachineConfigParser._validate_pin_mcu(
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
                MachineConfigParser._validate_pin_mcu(
                    section_name, attr, pin, declared
                )
        if graph.spindle_analog is not None:
            for attr in ("pwm_pin", "enable_pin"):
                MachineConfigParser._validate_pin_mcu(
                    "spindle_analog",
                    attr,
                    getattr(graph.spindle_analog, attr, None),
                    declared,
                )
        for section_name, tmc in graph.tmc2209s.items():
            MachineConfigParser._validate_pin_mcu(
                f"tmc2209 {section_name}",
                "uart_pin",
                tmc.uart_pin,
                declared,
            )
        for section_name, fan in graph.fans.items():
            MachineConfigParser._validate_pin_mcu(
                section_name, "pin", fan.pin, declared
            )
        for section_name, heater_fan in graph.heater_fans.items():
            MachineConfigParser._validate_pin_mcu(
                section_name, "pin", heater_fan.pin, declared
            )
        if graph.estop is not None:
            for attr in ("fault_pin", "out_pin"):
                MachineConfigParser._validate_pin_mcu(
                    "estop", attr, getattr(graph.estop, attr, None), declared
                )
        if graph.probe is not None:
            MachineConfigParser._validate_pin_mcu(
                "probe", "pin", graph.probe.pin, declared
            )
        for name, io_pin in [*graph.output_pins.items(), *graph.input_pins.items()]:
            MachineConfigParser._validate_pin_mcu(name, "pin", io_pin.pin, declared)
        for name, led in graph.neopixels.items():
            MachineConfigParser._validate_pin_mcu(f"neopixel {name}", "pin", led.pin, declared)
        for name, sensor in graph.temperature_sensors.items():
            if sensor.is_board_pin:
                MachineConfigParser._validate_pin_mcu(
                    f"temperature_sensor {name}", "sensor_pin", sensor.sensor_pin, declared
                )
        if graph.tool_length_sensor is not None:
            MachineConfigParser._validate_pin_mcu(
                "tool_length_sensor", "pin", graph.tool_length_sensor.pin, declared
            )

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

    def _sgthrs(self, section_name: str, section: configparser.SectionProxy) -> int | None:
        value = self._optional_int(section_name, section, "driver_SGTHRS")
        if value is not None and not 0 <= value <= 255:
            raise InvalidValueError(section_name, "driver_SGTHRS", str(value), "0 … 255")
        return value

    @staticmethod
    def _optional_string(
        section: configparser.SectionProxy,
        key: str,
    ) -> str | None:
        """Read ``key`` as a bare string.

        ``configparser`` takes a value completely literally — it does
        not unwrap quotes the way JSON/YAML/Python do, so an operator
        writing ``interface: "0"`` out of habit gets the value
        ``'"0"'``, quote characters and all. Left alone that leaks
        straight into any string this feeds — e.g. `hal_parport`'s
        `cfg=` line — as literal `"` characters, which is a HAL parse
        error (or worse, a value that loads but is silently wrong)
        rather than the harmless typo it should be. One matching pair
        of surrounding quotes is stripped; anything not fully wrapped
        (a stray leading/trailing quote) is left untouched rather than
        guessed at.
        """
        if key not in section:
            return None
        value = section[key].strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1].strip()
        return value or None

    def _required_string(
        self,
        section_name: str,
        section: configparser.SectionProxy,
        key: str,
    ) -> str:
        value = self._optional_string(section, key)
        if value is None:
            raise MissingRequiredKeywordError(section_name, key)
        return value

    def _optional_float(
        self,
        section_name: str,
        section: configparser.SectionProxy,
        key: str,
    ) -> float | None:
        value = self._optional_string(section, key)
        if value is None:
            return None
        try:
            return float(value)
        except ValueError as exc:
            raise InvalidValueError(section_name, key, value, "a number") from exc

    def _optional_int(
        self,
        section_name: str,
        section: configparser.SectionProxy,
        key: str,
    ) -> int | None:
        value = self._optional_string(section, key)
        if value is None:
            return None
        try:
            return int(value)
        except ValueError as exc:
            raise InvalidValueError(section_name, key, value, "an integer") from exc

    def _strict_bool(self, section_name: str, section: configparser.SectionProxy, key: str) -> bool | None:
        value = self._optional_bool(section, key)
        if value is None and self._optional_string(section, key) is not None:
            raise InvalidValueError(section_name, key, str(section[key]), "true or false")
        return value

    def _positive_or_none(self, section_name: str, section: configparser.SectionProxy, key: str) -> float | None:
        value = self._optional_float(section_name, section, key)
        if value is not None and value <= 0:
            raise InvalidValueError(section_name, key, str(value), "a number above 0")
        return value

    def _non_negative(self, section_name: str, section: configparser.SectionProxy, key: str, default: float) -> float:
        value = self._optional_float(section_name, section, key)
        if value is None:
            return default
        if value < 0:
            raise InvalidValueError(section_name, key, str(value), "a number not below 0")
        return value

    def _max_power(self, section_name: str, section: configparser.SectionProxy) -> float | None:
        """Klipper's ``max_power``: a heater's duty ceiling, 0.0 < x <= 1.0."""
        value = self._optional_float(section_name, section, "max_power")
        if value is not None and not 0.0 < value <= 1.0:
            raise InvalidValueError(section_name, "max_power", str(value), "above 0.0, at most 1.0")
        return value

    def _gear_ratio(self, section_name: str, section: configparser.SectionProxy) -> float | None:
        """Klipper's ``gear_ratio: 50:17`` (or ``80:16, 3:1``, chained) as
        the product of the ratios — motor turns per output turn."""
        raw = self._optional_string(section, "gear_ratio")
        if raw is None:
            return None
        ratio = 1.0
        for pair in raw.split(","):
            parts = pair.split(":")
            try:
                if len(parts) != 2:
                    raise ValueError
                a, b = float(parts[0]), float(parts[1])
            except ValueError as exc:
                raise InvalidValueError(section_name, "gear_ratio", raw, "<input>:<output>, e.g. 50:17") from exc
            if a <= 0 or b <= 0:
                raise InvalidValueError(section_name, "gear_ratio", raw, "ratios above 0")
            ratio *= a / b
        return ratio

    @staticmethod
    def _optional_bool(
        section: configparser.SectionProxy,
        key: str,
    ) -> bool | None:
        if key not in section:
            return None
        value = section[key].strip().lower()
        if value in {"true", "yes", "on", "1"}:
            return True
        if value in {"false", "no", "off", "0"}:
            return False
        return None


def _drop_indented_comments(text: str) -> str:
    """Remove indented ``#`` / ``;`` comment lines.

    Inside a multi-line value (``rising_ngc:`` and its indented G-code
    lines, Klipper style) configparser ends the value at a comment line
    and then rejects the next indented line. Only indented comments can
    sit inside a value; top-level ones stay, so line numbers in errors
    only shift after an indented comment.
    """
    return "".join(
        line for line in text.splitlines(keepends=True)
        if not (line[:1] in (" ", "\t") and line.strip().startswith(("#", ";")))
    )


def _option_present(section: configparser.SectionProxy, key: str) -> bool:
    """True when ``key`` is in ``section`` and has a non-empty value."""
    if key not in section:
        return False
    return section[key].strip() != ""


def _find_section_name_for_mcu(
    name: str,
    mcus: dict[str, MCU],
) -> str | None:
    """Best-effort recovery of the source section header for an MCU.

    The parser only stores :class:`MCU` records — not the section
    headers they came from — because historically there was at most
    one such section. With multi-MCU support the duplicate-section
    diagnostic would prefer the original ``[mcu]`` / ``[mcu NAME]``
    header for human consumption.

    Returns ``None`` when the lookup fails — the parser then falls
    back to ``section_name`` from the call site, which is always
    available and is sufficient for the toast message.
    """
    # The dataclass doesn't currently carry the source header, so we
    # only know whether the key exists. Without a richer record the
    # caller falls back to ``section_name``; this stays as a hook
    # for the future introspection layer to fill in.
    _ = name, mcus
    return None


def _option_stripped(section: configparser.SectionProxy, key: str) -> str | None:
    if key not in section:
        return None
    value = section[key].strip()
    return value or None


# Descriptive alias for clients that refer to the input dialect explicitly.
KlipperConfigParser = MachineConfigParser


def parse_config(source_path: str | Path) -> MachineConfigGraph:
    """Parse ``source_path`` using :class:`MachineConfigParser`."""

    return MachineConfigParser(source_path).parse()


__all__ = [
    "ConfigValidationError",
    "DuplicateFanError",
    "DuplicateHeaterError",
    "DuplicateMcuSectionError",
    "DuplicateSpindleError",
    "DuplicateStepperPinError",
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
    "derive_axis_letter",
    "derive_fan_name",
    "derive_heater_name",
    "derive_spindle_name",
    "parse_config",
    "split_pin",
]
