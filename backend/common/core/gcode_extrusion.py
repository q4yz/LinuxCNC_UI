"""Extrusion, velocity-extrusion ratio, path-length, and firmware-retraction
translation helpers for ``gcode_converter``.

Layer 1 of the ``gcode_converter`` module DAG (depends only on
``core.gcode_headers`` and ``core.velocity_extrusion``).
"""
from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING

from core.gcode_headers import _commented, _fmt, _grow_bounds
from core.velocity_extrusion import VE_AOUT

if TYPE_CHECKING:
    from core.gcode_converter import _State

_E_WORD = re.compile(r"[Ee]\s*[-+]?(?:\d+\.?\d*|\.\d+)")

#: Velocity extrusion: a new ratio within this share of LinuxCNC's current
#: one writes no M67 ...
RATIO_HYSTERESIS = 0.02
#: ... while the filament this adds or misses stays within this (mm, over
#: the whole file: 0.005 mm of 1.75 mm filament is 0.012 mm³).
RATIO_DRIFT_MM = 0.005


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _ve_line(q: float, why: str | None) -> str:
    """An ``M67`` ratio line; ``why`` ``None``: no comment (the one before
    every printing move — the comment was 9 MB of a 30 MB Benchy)."""
    line = f"M67 E{VE_AOUT} Q{_fmt(q)}"
    return f"{line}  ; [velocity extrusion: {why}]" if why else line


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _ve_zero(state: _State) -> str:
    """``M67 E0 Q0`` and a newline when the ratio is not 0 yet (velocity
    extrusion), else ``""`` — before every move that must not extrude:
    a travel, a Z hop, an extruder-only A move (LinuxCNC's path speed is
    then the A speed), M600 / a tool change, the end."""
    if not state.ve or state.ve_q == 0.0:
        return ""
    state.ve_q = 0.0
    return _ve_line(0.0, None) + "\n"  # before every travel: no comment


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _retraction(stripped: str, state: _State, comment: str, unretract: bool) -> tuple[str, str | None]:
    """A bare ``G10`` / ``G11``: the ``[firmware_retraction]`` move on A."""
    config = state.retraction
    length = config.retract_length if config is not None else 0.0
    if config is None or length <= 0:
        return _commented(stripped, "firmware retraction: no [firmware_retraction]", comment), \
            f"{stripped!r}: no [firmware_retraction] retract_length"
    if unretract != state.retracted:
        return _commented(stripped, "already " + ("unretracted" if unretract else "retracted"), comment), None
    if unretract:
        delta = length + config.unretract_extra_length
        speed = config.unretract_speed
    else:
        delta = -length
        speed = config.retract_speed
    state.retracted = not unretract
    state.a_total += delta
    state.a_used = True
    a = delta if state.xyz_relative else state.a_total
    line = _ve_zero(state) + f"G1 A{_fmt(a)} F{_fmt(speed * 60)}  ; [{stripped}: firmware retraction]" + (f" {comment}" if comment else "")
    if state.feed is not None:
        line += f"\nF{_fmt(state.feed)}  ; [the file's feed rate again]"
    return line, None


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _path_length(words: list[tuple[str, str]], state: _State, motion: int) -> float | None:
    """The move's length along its path (mm, 3D — motion.current-vel is the
    XYZ speed): a line's, or an arc's (radius × angle, helix with Z).
    ``None`` when it is not known (an absolute move from an unknown position)."""
    values = {k: float(v) for k, v in words if k in "XYZIJR"}
    if state.xyz_relative:
        sx = sy = sz = 0.0
    else:
        if state.x is None or state.y is None:
            if "X" in values or "Y" in values or motion in (2, 3):
                return None
        sx, sy = state.x or 0.0, state.y or 0.0
        sz = state.z if state.z is not None else 0.0
        if "Z" in values and state.z is None:
            return None
    ex = sx + values["X"] if state.xyz_relative and "X" in values else values.get("X", sx)
    ey = sy + values["Y"] if state.xyz_relative and "Y" in values else values.get("Y", sy)
    ez = sz + values["Z"] if state.xyz_relative and "Z" in values else values.get("Z", sz)
    dz = ez - sz
    if motion not in (2, 3):
        return math.sqrt((ex - sx) ** 2 + (ey - sy) ** 2 + dz ** 2)
    if "R" in values:
        r = values["R"]
        chord = math.hypot(ex - sx, ey - sy)
        if chord <= 0.0 or abs(r) * 2 < chord - 1e-9:
            return None
        half = math.asin(min(1.0, chord / (2 * abs(r))))
        sweep = 2 * half if r > 0 else 2 * math.pi - 2 * half
        return math.hypot(abs(r) * sweep, dz)
    cx, cy = sx + values.get("I", 0.0), sy + values.get("J", 0.0)
    r = math.hypot(sx - cx, sy - cy)
    if r <= 0.0:
        return None
    a0 = math.atan2(sy - cy, sx - cx)
    a1 = math.atan2(ey - cy, ex - cx)
    sweep = (a0 - a1) if motion == 2 else (a1 - a0)  # G2 clockwise
    sweep %= 2 * math.pi
    if sweep <= 1e-12:
        sweep = 2 * math.pi  # a full circle
    return math.hypot(r * sweep, dz)


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _extrude(code: str, words: list[tuple[str, str]], state: _State, comment: str) -> str:
    values = dict(words)
    e = float(values["E"])
    delta = e if state.e_relative else e - state.e_position
    state.e_position = state.e_position + delta if state.e_relative else e
    prefix = ""
    if state.ve:
        moved = _ve_extrude(code, words, state, comment, delta)
        if moved is not None:
            return moved
        prefix = _ve_zero(state)  # extruder-only: A, the ratio 0 first
    state.a_total += delta
    state.a_used = True
    if delta > 0 and any(letter in "XYZ" for letter, _ in words):
        state.filament += delta
    if delta > 0 and any(letter in "XY" for letter, _ in words):
        state.printing = True
        # the area of the print: the move's start and end (absolute moves)
        if not state.xyz_relative and state.x is not None and state.y is not None:
            _grow_bounds(state, state.x, state.y)
            _grow_bounds(state, float(values.get("X", state.x)), float(values.get("Y", state.y)))
    a = delta if state.xyz_relative else state.a_total
    converted = _E_WORD.sub(f"A{_fmt(a)}", code, count=1)
    return prefix + converted.rstrip() + (f"  {comment}" if comment else "")


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _ve_extrude(code: str, words: list[tuple[str, str]], state: _State, comment: str, delta: float) -> str | None:
    """A move with X / Y / Z and E, velocity extrusion: the ratio (``M67``)
    when it changes, then the move without ``E``; ``None`` for an
    extruder-only move or one whose length is not known (it keeps ``A``)."""
    letters = {letter for letter, _ in words}
    gcodes = [int(float(v)) for letter, v in words if letter == "G" and float(v) in (0, 1, 2, 3)]
    motion = gcodes[0] if gcodes else state.motion
    if not (letters & {"X", "Y", "Z"} or (motion in (2, 3) and letters & {"I", "J", "R"})):
        return None
    length = _path_length(words, state, 2 if motion == 2 else 3 if motion == 3 else 1)
    if length is None or length <= 1e-9:
        return None
    values = dict(words)
    if delta > 0:
        state.filament += delta
    if delta > 0 and letters & {"X", "Y"}:
        state.printing = True
        if not state.xyz_relative and state.x is not None and state.y is not None:
            _grow_bounds(state, state.x, state.y)
            _grow_bounds(state, float(values.get("X", state.x)), float(values.get("Y", state.y)))
    ratio = round(delta / length, 6)
    prefix = ""
    if ratio != state.ve_q:
        # A ratio within RATIO_HYSTERESIS of LinuxCNC's is kept (most of a
        # slicer's changes are its own rounding: one M67 less), as long as
        # the filament it adds or misses stays within RATIO_DRIFT_MM over
        # the whole file. When the drift budget is hit on a hysteresis-range
        # move, fold the accumulated drift back into this move's ratio
        # (clamped within RATIO_HYSTERESIS) so ve_drift returns toward 0
        # instead of staying pinned at ±RATIO_DRIFT_MM and spamming M67
        # (each M67 flushes LinuxCNC's G64 Q naive-CAM merger).
        within_hysteresis = (
            state.ve_q != 0.0 and ratio != 0.0 and (ratio > 0) == (state.ve_q > 0)
            and abs(state.ve_q - ratio) <= RATIO_HYSTERESIS * abs(ratio)
        )
        drift = state.ve_drift + (state.ve_q - ratio) * length
        if within_hysteresis and abs(drift) <= RATIO_DRIFT_MM:
            state.ve_drift = drift
        else:
            if within_hysteresis and state.ve_drift != 0.0:
                max_adj = RATIO_HYSTERESIS * abs(ratio)
                adj = max(-max_adj, min(max_adj, -state.ve_drift / length))
                adjusted = round(ratio + adj, 6)
                if adjusted != 0.0 and (adjusted > 0) == (ratio > 0):
                    state.ve_drift += (adjusted - ratio) * length
                    ratio = adjusted
            state.ve_q = ratio
            prefix = _ve_line(ratio, None) + "\n"
    move = re.sub(r"\s{2,}", " ", _E_WORD.sub("", code, count=1)).strip()
    if motion == 0:  # Marlin's G0 extrudes like G1; LinuxCNC's rapid never would
        move = re.sub(r"(?i)\bG0*0(?![0-9.])", "G1", move, count=1)
    return prefix + move + (f"  {comment}" if comment else "")


__all__ = [
    "RATIO_DRIFT_MM",
    "RATIO_HYSTERESIS",
    "_extrude",
    "_path_length",
    "_retraction",
    "_ve_extrude",
    "_ve_line",
    "_ve_zero",
]
