"""A homing routine's lines -> steps (`.agent/component/homing_override.md`)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

#: Axis letters LinuxCNC knows.
AXIS_LETTERS = "XYZABCUVW"

_COMMENT = re.compile(r"\([^)]*\)|;.*$")
_WORD = re.compile(r"([A-Za-z])\s*([-+]?[0-9]*\.?[0-9]*)")


class HomingRoutineError(ValueError):
    """A routine line that cannot run, with its 1-based line number."""

    def __init__(self, line_number: int, line: str, reason: str) -> None:
        self.line_number = line_number
        self.line = line
        self.reason = reason
        super().__init__(f"line {line_number} ({line.strip()!r}): {reason}")


@dataclass(frozen=True)
class HomingStep:
    """One step: ``home`` (``axes`` empty = every joint), ``z_tilt``,
    ``bed_mesh``, ``level`` (G29) or ``mdi``."""

    kind: str
    line: str
    axes: tuple[str, ...] = field(default_factory=tuple)


# @intent:INT-0030 Homing routines are Klipper-style G-code where G28 means home
def _is_g28(value: str) -> bool:
    try:
        return float(value) == 28.0
    except ValueError:
        return False


# @intent:INT-0030 Homing routines are Klipper-style G-code where G28 means home
def _is_g(words: list[tuple[str, str]], number: float) -> bool:
    try:
        return any(letter == "G" and float(value) == number for letter, value in words)
    except ValueError:
        return False


# @intent:INT-0030 Homing routines are Klipper-style G-code where G28 means home
def parse_homing_routine(text: str) -> list[HomingStep]:
    """The routine's steps, in order. Blank and comment-only lines are
    dropped; raises :class:`HomingRoutineError` for a ``G28`` line that
    also carries other commands."""
    steps: list[HomingStep] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        code = _COMMENT.sub("", line).strip()
        if not code:
            continue
        if code.upper() == "Z_TILT_ADJUST":
            steps.append(HomingStep(kind="z_tilt", line=line))
            continue
        if code.upper().split()[0] == "BED_MESH_CALIBRATE":
            steps.append(HomingStep(kind="bed_mesh", line=line))
            continue
        words = [(letter.upper(), value) for letter, value in _WORD.findall(code)]
        if [letter for letter, _ in words if letter != "N"] == ["G"] and _is_g(words, 29.0):
            steps.append(HomingStep(kind="level", line=line))
            continue
        if not any(letter == "G" and _is_g28(value) for letter, value in words):
            steps.append(HomingStep(kind="mdi", line=line))
            continue
        axes: list[str] = []
        for letter, value in words:
            if letter == "G" and _is_g28(value):
                continue
            if letter == "N":
                continue
            if letter not in AXIS_LETTERS:
                raise HomingRoutineError(
                    number, raw, "G28 homes axes; put other commands on their own line"
                )
            if letter not in axes:
                axes.append(letter)
        steps.append(HomingStep(kind="home", line=line, axes=tuple(axes)))
    return steps


# @intent:INT-0030 Homing routines are Klipper-style G-code where G28 means home
def homed_axes(steps: list[HomingStep]) -> set[str] | None:
    """The axis letters the routine homes, or ``None`` when a bare
    ``G28`` homes them all."""
    homed: set[str] = set()
    for step in steps:
        if step.kind != "home":
            continue
        if not step.axes:
            return None
        homed.update(step.axes)
    return homed


__all__ = ["AXIS_LETTERS", "HomingRoutineError", "HomingStep", "homed_axes", "parse_homing_routine"]
