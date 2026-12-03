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
#: The longest run merged into one line (moves).
MAX_RUN = 64

_WORD = re.compile(r"([A-Za-z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")


def _fmt(value: float) -> str:
    text = f"{value:.5f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


@dataclass
class _Modal:
    xyz_relative: bool = False
    e_relative: bool = False
    x: float | None = None
    y: float | None = None
    z: float | None = None
    e: float = 0.0
    feed: float | None = None


@dataclass
class _Run:
    start: tuple[float, float]
    feed_word: str | None  # the first move's F, written on the merged line
    ratio: float           # the first move's extrusion per mm
    lines: list[int] = field(default_factory=list)
    points: list[tuple[float, float]] = field(default_factory=list)
    e_sum: float = 0.0
    e_end: float = 0.0


@dataclass
class MergeResult:
    #: line index -> the merged line that replaces it
    replace: dict[int, str]
    #: line indexes merged into a later line (dropped)
    drop: set[int]

    @property
    def merged(self) -> int:
        return len(self.drop)


def _distance_to_chord(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float]:
    """``(distance from p to segment a-b, p's position along it 0..1)``."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length_sq = dx * dx + dy * dy
    if length_sq <= 0.0:
        return math.hypot(p[0] - a[0], p[1] - a[1]), 0.0
    t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length_sq
    tc = min(max(t, 0.0), 1.0)
    return math.hypot(p[0] - (a[0] + tc * dx), p[1] - (a[1] + tc * dy)), t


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


def merge_short_moves(lines: list[str], tolerance: float = MERGE_TOLERANCE_MM) -> MergeResult:
    """Find the runs to merge in the slicer's ``lines`` (see the module
    docstring). ``lines`` is not changed."""
    result = MergeResult(replace={}, drop=set())
    modal = _Modal()
    run: _Run | None = None

    def flush() -> None:
        nonlocal run
        if run is not None and len(run.lines) >= 2:
            end = run.points[-1]
            e = run.e_sum if modal.e_relative else run.e_end
            words = [f"G1 X{_fmt(end[0])} Y{_fmt(end[1])} E{_fmt(e)}"]
            if run.feed_word is not None:
                words.append(f"F{run.feed_word}")
            result.replace[run.lines[-1]] = " ".join(words)
            result.drop.update(run.lines[:-1])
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
            _track(words, values, g_words, m_words, modal)
            continue

        x, y, de, length = candidate
        point = (x, y)
        if run is not None:
            fits = (
                len(run.lines) < MAX_RUN
                and abs(de - run.ratio * length) <= RATIO_TOLERANCE * run.ratio * length + E_ROUNDING
                and _fits(run, point, tolerance)
            )
            if not fits:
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


def _printing_move(words, letters, values, g_words, comment, modal: _Modal, run: _Run | None):
    """``(x, y, e delta, length)`` when this line is a plain printing move
    that may join a run, else ``None``."""
    if comment.strip() or modal.xyz_relative or g_words != [1.0]:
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
