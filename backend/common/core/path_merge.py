"""Merge runs of short printing moves into longer lines (before conversion).

Slicers write curved walls as hundreds of 0.1-0.3 mm lines (the model's
mesh facets; arc fitting rarely fits an outer wall). LinuxCNC 2.9 cannot
build a blend arc between such short lines (each one is used up by the
blend at its other end) and takes the joint at its "tangent kink" speed:
the tool nearly stops at many joints and the nozzle leaves a bump.

:func:`merge_short_moves` replaces a run of consecutive printing moves
with one line from the run's start to its end when every point of the run
stays within :data:`MERGE_TOLERANCE_MM` of that line. The filament is
kept: the merged line carries the run's whole extrusion. A run ends at
anything that is not a plain printing move: a comment (feature or layer
change, object marker), a travel or retraction, Z, a new feed rate, an
arc, a change of the extrusion per mm (a different line width), or a
backwards step.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Iterable, Iterator

#: The most a merged line may move a point of the slicer's path (mm): the
#: default of the machine-wide setting ``slicer.merge_tolerance``.
MERGE_TOLERANCE_MM = 0.02
#: The setting's range: 0 merges nothing; above 0.05 a merged line would
#: start to visibly cut a curve.
MERGE_TOLERANCE_MAX_MM = 0.05
#: A move's extrusion per mm may differ this much from the run's first.
RATIO_TOLERANCE = 0.10
#: Absorbs the slicer's E rounding (5 decimals) on very short moves.
E_ROUNDING = 2e-4
#: The longest run merged into one line or arc (moves).
MAX_RUN = 64
#: Fitted G2/G3 arc bounds (mm / degrees): smaller radii are sharp corners,
#: larger ones are already nearly straight lines; sweep capped at 180 deg.
ARC_MIN_RADIUS_MM = 1.0
ARC_MAX_RADIUS_MM = 500.0
ARC_MIN_SWEEP_RAD = math.radians(5.0)
ARC_MAX_SWEEP_RAD = math.pi
#: LinuxCNC's arc endpoint radius match limit is 0.0127 mm (0.0005 in);
#: keep fitted arcs well inside it after 5-decimal formatting.
ARC_RADIUS_MATCH_MM = 1e-4

_WORD = re.compile(r"([A-Za-z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")


# @intent:INT-0026 Runs of short printing moves are merged into lines within a chord tolerance
def _fmt(value: float) -> str:
    text = f"{value:.5f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


@dataclass
class _Modal:
    xyz_relative: bool = False
    e_relative: bool = False
    motion: int | None = None
    x: float | None = None
    y: float | None = None
    z: float | None = None
    e: float = 0.0
    feed: float | None = None


@dataclass
class _Run:
    start: tuple[float, float]
    feed_word: str | None  # the first move's F, written on the merged line / arc
    ratio: float           # the first move's extrusion per mm
    lines: list[int] = field(default_factory=list)
    points: list[tuple[float, float]] = field(default_factory=list)
    e_sum: float = 0.0
    e_end: float = 0.0
    arc: tuple[bool, float, float] | None = None  # (cw, i_off, j_off) when fitted as G2/G3
    first_raw: str = ""


@dataclass
class MergeResult:
    #: line index -> the merged line that replaces it
    replace: dict[int, str]
    #: line indexes merged into a later line (dropped)
    drop: set[int]

    # @intent:INT-0026 Runs of short printing moves are merged into lines within a chord tolerance
    @property
    def merged(self) -> int:
        return len(self.drop)


# @intent:INT-0026 Runs of short printing moves are merged into lines within a chord tolerance
def _distance_to_chord(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float]:
    """``(distance from p to segment a-b, p's position along it 0..1)``."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length_sq = dx * dx + dy * dy
    if length_sq <= 0.0:
        return math.hypot(p[0] - a[0], p[1] - a[1]), 0.0
    t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length_sq
    tc = min(max(t, 0.0), 1.0)
    return math.hypot(p[0] - (a[0] + tc * dx), p[1] - (a[1] + tc * dy)), t


# @intent:INT-0026 Runs of short printing moves are merged into lines within a chord tolerance
def _fits(run: _Run, end: tuple[float, float], tolerance: float) -> bool:
    """Every point of ``run`` within ``tolerance`` of the line start-end,
    in order along it."""
    last_t = 0.0
    for point in run.points:
        distance, t = _distance_to_chord(point, run.start, end)
        if distance > tolerance or t <= last_t or t >= 1.0:
            return False
        last_t = t
    return True


# @intent:INT-0026 Runs of short printing moves are merged into lines within a chord tolerance
def _fit_arc(start: tuple[float, float], points: list[tuple[float, float]], end: tuple[float, float],
             tolerance: float) -> tuple[bool, float, float] | None:
    """Fit a G2/G3 circular arc to ``[start, *points, end]`` within
    ``tolerance``. Returns ``(cw, i_off, j_off)`` or ``None``."""
    pts = [start, *points, end]
    if len(pts) < 4:  # at least 3 segments (4 points) so a 2-segment corner never becomes an arc
        return None
    ax, ay = pts[0]
    bx, by = pts[len(pts) // 2]
    cx_, cy_ = pts[-1]
    denom = 2.0 * (ax * (by - cy_) + bx * (cy_ - ay) + cx_ * (ay - by))
    if abs(denom) < 1e-9:
        return None
    a2, b2, c2 = ax * ax + ay * ay, bx * bx + by * by, cx_ * cx_ + cy_ * cy_
    ox = (a2 * (by - cy_) + b2 * (cy_ - ay) + c2 * (ay - by)) / denom
    oy = (a2 * (cx_ - bx) + b2 * (ax - cx_) + c2 * (bx - ax)) / denom
    radius = math.hypot(ax - ox, ay - oy)
    if not (ARC_MIN_RADIUS_MM <= radius <= ARC_MAX_RADIUS_MM):
        return None
    cw = denom < 0.0
    prev_ang = math.atan2(ay - oy, ax - ox)
    total_sweep = 0.0
    for px, py in pts[1:]:
        if abs(math.hypot(px - ox, py - oy) - radius) > tolerance:
            return None
        ang = math.atan2(py - oy, px - ox)
        step = (prev_ang - ang) % (2.0 * math.pi) if cw else (ang - prev_ang) % (2.0 * math.pi)
        if step <= 1e-9 or step >= math.pi / 2.0:
            return None
        total_sweep += step
        prev_ang = ang
    if not (ARC_MIN_SWEEP_RAD <= total_sweep <= ARC_MAX_SWEEP_RAD):
        return None
    # Verify exact LinuxCNC radius match after 5-decimal formatting.
    sx_f, sy_f = float(_fmt(ax)), float(_fmt(ay))
    ex_f, ey_f = float(_fmt(cx_)), float(_fmt(cy_))
    i_f, j_f = float(_fmt(ox - sx_f)), float(_fmt(oy - sy_f))
    r_start = math.hypot(i_f, j_f)
    r_end = math.hypot(ex_f - (sx_f + i_f), ey_f - (sy_f + j_f))
    if r_start <= 0.0 or abs(r_start - r_end) > ARC_RADIUS_MATCH_MM:
        return None
    return cw, i_f, j_f


# @intent:INT-0026 Runs of short printing moves are merged into lines within a chord tolerance
def merge_short_moves(lines: list[str], tolerance: float = MERGE_TOLERANCE_MM) -> MergeResult:
    """Find the runs to merge in the slicer's ``lines`` (see the module
    docstring). ``lines`` is not changed."""
    result = MergeResult(replace={}, drop=set())
    modal = _Modal()
    run: _Run | None = None
    emitted_arc = False

    # @intent:INT-0026 Runs of short printing moves are merged into lines within a chord tolerance
    def flush() -> None:
        nonlocal run, emitted_arc
        if run is not None and len(run.lines) >= 2:
            end = run.points[-1]
            e = run.e_sum if modal.e_relative else run.e_end
            if run.arc is not None:
                cw, i_off, j_off = run.arc
                code = "G2" if cw else "G3"
                words = [f"{code} X{_fmt(end[0])} Y{_fmt(end[1])} I{_fmt(i_off)} J{_fmt(j_off)} E{_fmt(e)}"]
                emitted_arc = True
            else:
                words = [f"G1 X{_fmt(end[0])} Y{_fmt(end[1])} E{_fmt(e)}"]
                emitted_arc = False
            if run.feed_word is not None:
                words.append(f"F{run.feed_word}")
            result.replace[run.lines[-1]] = " ".join(words)
            result.drop.update(run.lines[:-1])
        elif run is not None and len(run.lines) == 1 and emitted_arc:
            idx = run.lines[0]
            line_raw = lines[idx]
            if not re.match(r"^\s*G0*[0-3]\b", line_raw, re.IGNORECASE):
                result.replace[idx] = "G1 " + line_raw.lstrip()
            emitted_arc = False
        run = None

    for index, raw in enumerate(lines):
        code, _, comment = raw.partition(";")
        words = [(letter.upper(), value) for letter, value in _WORD.findall(code)]
        if not words:
            if comment or raw.strip():
                flush()  # a comment line: a feature, layer or object boundary
            continue
        letters = {letter for letter, _ in words}
        values = {letter: value for letter, value in words}
        g_words = [float(value) for letter, value in words if letter == "G"]
        m_words = [float(value) for letter, value in words if letter == "M"]

        candidate = _printing_move(words, letters, values, g_words, comment, modal, run)
        if candidate is None:
            flush()
            if emitted_arc and (g_words or (letters & {"X", "Y", "Z"})):
                if not g_words and modal.motion == 1:
                    result.replace[index] = "G1 " + raw.lstrip()
                emitted_arc = False
            _track(words, values, g_words, m_words, modal)
            continue

        x, y, de, length = candidate
        point = (x, y)
        if run is not None:
            ratio_ok = (
                len(run.lines) < MAX_RUN
                and abs(de - run.ratio * length) <= RATIO_TOLERANCE * run.ratio * length + E_ROUNDING
            )
            if ratio_ok and _fits(run, point, tolerance):
                run.arc = None
            elif ratio_ok and (arc := _fit_arc(run.start, run.points, point, tolerance)) is not None:
                run.arc = arc
            else:
                flush()
        if run is None and modal.x is not None and modal.y is not None:
            run = _Run(start=(modal.x, modal.y), feed_word=values.get("F"), ratio=de / length)
        if run is not None:
            run.lines.append(index)
            run.points.append(point)
            run.e_sum += de
        _track(words, values, g_words, m_words, modal)
        if run is not None:
            run.e_end = modal.e
    flush()
    return result


# @intent:INT-0026 Runs of short printing moves are merged into lines within a chord tolerance
def iter_merged_lines(
    lines: "Iterable[str]",
    tolerance: float = MERGE_TOLERANCE_MM,
    stats: list[int] | None = None,
) -> "Iterator[tuple[int, str]]":
    """Streaming counterpart of :func:`merge_short_moves`: yields
    ``(1-based line number, line)`` keeping at most :data:`MAX_RUN` moves
    in memory. If ``stats`` is a 1-element list, ``stats[0]`` is
    incremented by the number of merged (dropped) moves."""
    modal = _Modal()
    run: _Run | None = None
    emitted_arc = False
    pending_blanks: list[tuple[int, str]] = []

    # @intent:INT-0026 Runs of short printing moves are merged into lines within a chord tolerance
    def flush() -> "Iterator[tuple[int, str]]":
        nonlocal run, emitted_arc
        if run is not None and len(run.lines) >= 2:
            end = run.points[-1]
            e = run.e_sum if modal.e_relative else run.e_end
            if run.arc is not None:
                cw, i_off, j_off = run.arc
                code = "G2" if cw else "G3"
                words = [f"{code} X{_fmt(end[0])} Y{_fmt(end[1])} I{_fmt(i_off)} J{_fmt(j_off)} E{_fmt(e)}"]
                emitted_arc = True
            else:
                words = [f"G1 X{_fmt(end[0])} Y{_fmt(end[1])} E{_fmt(e)}"]
                emitted_arc = False
            if run.feed_word is not None:
                words.append(f"F{run.feed_word}")
            if stats is not None:
                stats[0] += len(run.lines) - 1
            out = (run.lines[-1], " ".join(words))
            run = None
            yield out
        elif run is not None and len(run.lines) == 1:
            line_raw = run.first_raw
            if emitted_arc:
                if not re.match(r"^\s*G0*[0-3]\b", line_raw, re.IGNORECASE):
                    line_raw = "G1 " + line_raw.lstrip()
                emitted_arc = False
            out = (run.lines[0], line_raw)
            run = None
            yield out
        else:
            run = None
        if pending_blanks:
            yield from pending_blanks
            pending_blanks.clear()

    for number, raw in enumerate(lines, start=1):
        code, _, comment = raw.partition(";")
        words = [(letter.upper(), value) for letter, value in _WORD.findall(code)]
        if not words:
            if comment or raw.strip():
                yield from flush()
                yield number, raw
            elif run is not None:
                pending_blanks.append((number, raw))
            else:
                yield number, raw
            continue
        letters = {letter for letter, _ in words}
        values = {letter: value for letter, value in words}
        g_words = [float(value) for letter, value in words if letter == "G"]
        m_words = [float(value) for letter, value in words if letter == "M"]

        candidate = _printing_move(words, letters, values, g_words, comment, modal, run)
        if candidate is None:
            yield from flush()
            out_line = raw
            if emitted_arc and (g_words or (letters & {"X", "Y", "Z"})):
                if not g_words and modal.motion == 1:
                    out_line = "G1 " + raw.lstrip()
                emitted_arc = False
            _track(words, values, g_words, m_words, modal)
            yield number, out_line
            continue

        x, y, de, length = candidate
        point = (x, y)
        if run is not None:
            ratio_ok = (
                len(run.lines) < MAX_RUN
                and abs(de - run.ratio * length) <= RATIO_TOLERANCE * run.ratio * length + E_ROUNDING
            )
            if ratio_ok and _fits(run, point, tolerance):
                run.arc = None
            elif ratio_ok and (arc := _fit_arc(run.start, run.points, point, tolerance)) is not None:
                run.arc = arc
            else:
                yield from flush()
        if pending_blanks:
            yield from pending_blanks
            pending_blanks.clear()
        if run is None and modal.x is not None and modal.y is not None:
            run = _Run(start=(modal.x, modal.y), feed_word=values.get("F"), ratio=de / length, first_raw=raw)
        if run is not None:
            run.lines.append(number)
            run.points.append(point)
            run.e_sum += de
        _track(words, values, g_words, m_words, modal)
        if run is not None:
            run.e_end = modal.e
    yield from flush()


# @intent:INT-0026 Runs of short printing moves are merged into lines within a chord tolerance
def _printing_move(words, letters, values, g_words, comment, modal: _Modal, run: _Run | None):
    """``(x, y, e delta, length)`` when this line is a plain printing move
    that may join a run, else ``None``."""
    is_g1 = g_words == [1.0] or (not g_words and modal.motion == 1)
    if comment.strip() or modal.xyz_relative or not is_g1:
        return None
    if not letters <= {"G", "X", "Y", "E", "F"} or "E" not in letters or not ({"X", "Y"} & letters):
        return None
    if len(words) != len(letters):
        return None  # a repeated word
    if modal.x is None or modal.y is None:
        return None
    if "F" in values:
        feed = float(values["F"])
        if run is not None and feed != modal.feed:
            return None  # a new feed rate ends the run (it may start the next)
    x = float(values.get("X", modal.x))
    y = float(values.get("Y", modal.y))
    e = float(values["E"])
    de = e if modal.e_relative else e - modal.e
    length = math.hypot(x - modal.x, y - modal.y)
    if de <= 0.0 or length <= 1e-6:
        return None
    return x, y, de, length


# @intent:INT-0026 Runs of short printing moves are merged into lines within a chord tolerance
def _track(words, values, g_words, m_words, modal: _Modal) -> None:
    """Follow the modal state and the position like the printer would."""
    for m in m_words:
        if m == 82:
            modal.e_relative = False
        elif m == 83:
            modal.e_relative = True
    for g in g_words:
        if g == 90:
            modal.xyz_relative = False
            modal.e_relative = False
        elif g == 91:
            modal.xyz_relative = True
            modal.e_relative = True
        elif g in (0.0, 1.0, 2.0, 3.0):
            modal.motion = int(g)
    if 92.0 in g_words:
        for axis in ("X", "Y", "Z"):
            if axis in values:
                setattr(modal, axis.lower(), float(values[axis]))
        if "E" in values:
            modal.e = float(values["E"])
        return
    if any(g in (28.0,) for g in g_words):
        modal.x = modal.y = modal.z = None  # homed: position unknown here
        return
    if "F" in values:
        modal.feed = float(values["F"])
    moving = any(g in (0.0, 1.0, 2.0, 3.0) for g in g_words) or (not g_words and not m_words)
    if not moving:
        return
    for axis in ("X", "Y", "Z"):
        if axis in values:
            value = float(values[axis])
            current = getattr(modal, axis.lower())
            if modal.xyz_relative:
                setattr(modal, axis.lower(), None if current is None else current + value)
            else:
                setattr(modal, axis.lower(), value)
    if "E" in values:
        value = float(values["E"])
        modal.e = modal.e + value if modal.e_relative else value
