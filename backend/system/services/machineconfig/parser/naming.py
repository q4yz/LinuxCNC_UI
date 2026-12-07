"""Canonical name, pin-splitting, and board-chip derivation helpers."""

from __future__ import annotations

import re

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


# @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
def chip_for_board(board: str | None) -> str | None:
    """``"lpc17xx"`` for an LPC1768 / LPC1769 board name, else ``None``
    (STM32, the default): the Remora router loads ``remora_lpc`` instead
    of ``remora-spi`` and skips the SD-card config sync for it."""
    return "lpc17xx" if board and _LPC_BOARD.search(board) else None


# @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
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

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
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


# @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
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


# @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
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


# @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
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


# @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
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


# @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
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
