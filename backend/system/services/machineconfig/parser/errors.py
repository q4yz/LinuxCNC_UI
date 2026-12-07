"""Structured validation errors raised by the machine-configuration parser."""

from __future__ import annotations

import configparser
from typing import Any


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

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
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


# @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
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
