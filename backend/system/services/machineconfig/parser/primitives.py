"""Scalar coercion mixins and low-level INI helper functions."""

from __future__ import annotations

import configparser
from typing import TYPE_CHECKING

from .errors import InvalidValueError, MissingRequiredKeywordError

if TYPE_CHECKING:
    from models.machineconfig import MCU


class PrimitivesMixin:
    """Mixin providing typed INI option readers and scalar coercions."""

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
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

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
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

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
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

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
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

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _strict_bool(self, section_name: str, section: configparser.SectionProxy, key: str) -> bool | None:
        value = self._optional_bool(section, key)
        if value is None and self._optional_string(section, key) is not None:
            raise InvalidValueError(section_name, key, str(section[key]), "true or false")
        return value

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _positive_or_none(self, section_name: str, section: configparser.SectionProxy, key: str) -> float | None:
        value = self._optional_float(section_name, section, key)
        if value is not None and value <= 0:
            raise InvalidValueError(section_name, key, str(value), "a number above 0")
        return value

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _non_negative(self, section_name: str, section: configparser.SectionProxy, key: str, default: float) -> float:
        value = self._optional_float(section_name, section, key)
        if value is None:
            return default
        if value < 0:
            raise InvalidValueError(section_name, key, str(value), "a number not below 0")
        return value

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _max_power(self, section_name: str, section: configparser.SectionProxy) -> float | None:
        """Klipper's ``max_power``: a heater's duty ceiling, 0.0 < x <= 1.0."""
        value = self._optional_float(section_name, section, "max_power")
        if value is not None and not 0.0 < value <= 1.0:
            raise InvalidValueError(section_name, "max_power", str(value), "above 0.0, at most 1.0")
        return value

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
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

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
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

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    @staticmethod
    def _ngc_lines(section: configparser.SectionProxy, key: str) -> str | None:
        if key not in section:
            return None
        lines = [line.strip() for line in section[key].splitlines()]
        return "\n".join(line for line in lines if line and not line.startswith(("#", ";"))) or None


# @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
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


# @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
def _option_present(section: configparser.SectionProxy, key: str) -> bool:
    """True when ``key`` is in ``section`` and has a non-empty value."""
    if key not in section:
        return False
    return section[key].strip() != ""


# @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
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


# @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
def _option_stripped(section: configparser.SectionProxy, key: str) -> str | None:
    if key not in section:
        return None
    value = section[key].strip()
    return value or None
