"""KAMP's ``LINE_PURGE``: a purge line just in front of the print.

A slicer's start G-code for Klipper with KAMP ends with ``LINE_PURGE``
(KAMP's macro; ``ADAPTIVE_PURGE`` is taken as the same). The G-code
converter turns it into a line ``purge_margin`` mm in front of (below in
Y) the area the print extrudes in (``; LINUXCNC_UI_BOUNDS:``), centred on
the print in X, ``purge_amount`` mm long, extruding ``purge_amount`` mm of
filament at ``flow_rate`` mm³/s, at ``purge_height`` — inside the bed
(the X / Y travel). The machine's ``[adaptive_purge]`` sets the values
(KAMP's names); without the section, KAMP's defaults.

The print's area is known only once the whole file was read: the
converter writes :func:`placeholder` where the file asks for the purge
and :func:`purge_lines` fills it in at the end, from the converter's
state at that place (:class:`PurgePoint`).

After the line the extruder retracts :data:`RETRACT_MM` (like KAMP) and A
is set back to where the file's own A count stands (``G92 A``): the
print's absolute A values go on unchanged.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from core.gcode_extrusion import _ve_line
from core.gcode_headers import _fmt
from models.machineconfig.HardwareJsonModels import AdaptivePurge

#: The slicer's purge command (KAMP's ``LINE_PURGE``).
PURGE_COMMAND = re.compile(r"^\s*(?:LINE_PURGE|ADAPTIVE_PURGE)\b", re.IGNORECASE)
#: 1.75 mm filament (mm²): KAMP's speed = flow_rate / 5 is this, rounded.
FILAMENT_AREA = math.pi * (1.75 / 2) ** 2
#: The retraction after the line (mm, mm/min) — KAMP's.
RETRACT_MM = 0.5
RETRACT_F = 2100.0
#: The Z lift after the line: purge_height × this, at this speed (mm/min).
LIFT_FACTOR = 2.0
LIFT_F = 600.0
#: A line shorter than this (mm: the bed has no room) is not written.
MIN_LENGTH = 5.0

_PLACEHOLDER = "\x00purge:"


@dataclass(frozen=True)
class PurgePoint:
    """The converter's state where the file asks for the purge."""

    source: str           # the file's line (LINE_PURGE)
    a_total: float        # the absolute A written so far
    xyz_relative: bool    # G91 at that place
    ve: bool              # velocity extrusion
    ve_q: float           # the extrusion ratio LinuxCNC has there
    feed: float | None    # the file's F there
    motion: int           # the modal G0 / G1 / G2 / G3 there


# @intent:INT-0028 KAMP's LINE_PURGE becomes a purge line in front of the print area
def placeholder(index: int) -> str:
    return f"{_PLACEHOLDER}{index}"


# @intent:INT-0028 KAMP's LINE_PURGE becomes a purge line in front of the print area
def placeholder_index(line: str) -> int | None:
    if not line.startswith(_PLACEHOLDER):
        return None
    try:
        return int(line[len(_PLACEHOLDER):])
    except ValueError:
        return None


# @intent:INT-0028 KAMP's LINE_PURGE becomes a purge line in front of the print area
def purge_lines(point: PurgePoint, purge: AdaptivePurge,
                bounds: list[float] | None,
                bed: tuple[float, float, float, float] | None) -> tuple[str, str | None]:
    """The purge's NGC lines (one entry, ``\\n``-joined) and a note when
    no line is written (no print area, no room on the bed)."""
    source = point.source
    if bounds is None:
        return f"; {source}  ; [no purge line: the file extrudes nowhere]", f"{source!r}: no print area, no purge line"
    x0, y0, x1, _y1 = bounds
    lo_x, lo_y, hi_x = (bed[0], bed[1], bed[2]) if bed is not None else (-math.inf, -math.inf, math.inf)
    length = purge.purge_amount
    start = max((x0 + x1) / 2 - length / 2, lo_x)
    end = min(start + length, hi_x)
    y = max(y0 - purge.purge_margin, lo_y)
    if end - start < MIN_LENGTH:
        return (f"; {source}  ; [no purge line: no room on the bed]",
                f"{source!r}: no room for the purge line on the bed")
    amount = purge.purge_amount * (end - start) / length
    feed = round(purge.flow_rate / FILAMENT_AREA * (end - start) / amount * 60.0, 1)
    height = purge.purge_height

    head = f"; {source}  ; [adaptive purge line: X{_fmt(start)}..{_fmt(end)} Y{_fmt(y)}, {_fmt(amount)} mm filament]"
    lines = [head]
    if point.xyz_relative:
        lines.append("G90  ; [purge: absolute moves]")
    if point.ve and point.ve_q != 0.0:
        lines.append(_ve_line(0.0, "purge: travel"))
    lines += [f"G0 X{_fmt(start)} Y{_fmt(y)}", f"G0 Z{_fmt(height)}"]
    a = point.a_total
    if purge.tip_distance > 0:
        a += purge.tip_distance
        lines.append(f"G1 A{_fmt(a)} F{_fmt(feed)}  ; [purge: the filament tip to the nozzle]")
    if point.ve:
        lines += [_ve_line(round(amount / (end - start), 6), "purge line"),
                  f"G1 X{_fmt(end)} F{_fmt(feed)}",
                  _ve_line(0.0, "purge done")]
    else:
        a += amount
        lines.append(f"G1 X{_fmt(end)} A{_fmt(a)} F{_fmt(feed)}")
    a -= RETRACT_MM
    lines += [f"G1 A{_fmt(a)} F{_fmt(RETRACT_F)}  ; [purge: retract]",
              f"G92 A{_fmt(point.a_total)}  ; [purge: A as the file counts it]",
              f"G{0 if point.motion == 0 else 1} Z{_fmt(height * LIFT_FACTOR)} F{_fmt(LIFT_F)}"]
    if point.ve and point.ve_q != 0.0:
        lines.append(_ve_line(point.ve_q, "the file's ratio again"))
    if point.xyz_relative:
        lines.append("G91  ; [purge: the file's relative moves again]")
    if point.feed is not None:
        lines.append(f"F{_fmt(point.feed)}  ; [the file's feed rate again]")
    return "\n".join(lines), None


__all__ = [
    "FILAMENT_AREA",
    "PURGE_COMMAND",
    "PurgePoint",
    "placeholder",
    "placeholder_index",
    "purge_lines",
]
