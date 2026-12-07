"""The probe's ``z_offset`` over the bed temperature.

An inductive probe senses the steel / the build plate differently when it
and the bed are warm: its trigger height moves by a few hundredths of a
millimetre between a cold and a 60 °C bed. ``PROBE_CALIBRATE`` (the paper
test) measures the true ``z_offset`` at the bed temperature it runs at;
each ``ACCEPT`` keeps that as one point, ``(bed °C, z_offset)``, in
``calibration.ini`` (``[CALIBRATION] PROBE_Z_OFFSET_TEMPS``). With two
points or more, probing uses the ``z_offset`` of the bed temperature at
the time instead of the single value:

* 2 points: the straight line through them;
* 3 points or more: the least-squares parabola (e.g. ambient, 45, 55 °C);
* outside the measured range: the curve's tangent at its end (straight,
  never the parabola's own bend), flagged as extrapolated.

A new point within :data:`MERGE_WITHIN_C` of an existing one replaces it
(the test repeated at the same temperature).
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

#: A new point this close (°C) to an existing one replaces it.
MERGE_WITHIN_C = 3.0
#: At most this many points are kept (the oldest temperatures go first when
#: more would be added — in practice a handful).
MAX_POINTS = 8
#: Points closer than this (°C) do not make a slope: a curve needs a spread.
MIN_SPREAD_C = 5.0
#: Beyond this far (°C) outside the measured range the console warns.
EXTRAPOLATION_WARN_C = 15.0

Point = tuple[float, float]


# @intent:INT-0034 Calibration results live in calibration.ini and override the generated profile
def parse_points(text: str | None) -> list[Point]:
    """``"21.5:1.234 45:1.251"`` -> ``[(21.5, 1.234), (45.0, 1.251)]``
    (sorted by temperature; bad entries are skipped)."""
    points: list[Point] = []
    for item in (text or "").replace(",", " ").split():
        temp, sep, offset = item.partition(":")
        if not sep:
            continue
        try:
            t, z = float(temp), float(offset)
        except ValueError:
            continue
        if math.isfinite(t) and math.isfinite(z):
            points.append((t, z))
    return sorted(points)


# @intent:INT-0034 Calibration results live in calibration.ini and override the generated profile
def format_points(points: Iterable[Point]) -> str:
    return " ".join(f"{t:.1f}:{z:.4f}" for t, z in sorted(points))


# @intent:INT-0034 Calibration results live in calibration.ini and override the generated profile
def add_point(points: Sequence[Point], temp: float, z_offset: float) -> list[Point]:
    """``points`` with ``(temp, z_offset)``: replacing one within
    :data:`MERGE_WITHIN_C`, at most :data:`MAX_POINTS` kept (the one
    farthest from the new temperature goes)."""
    kept = [p for p in points if abs(p[0] - temp) > MERGE_WITHIN_C]
    while len(kept) >= MAX_POINTS:
        kept.remove(max(kept, key=lambda p: abs(p[0] - temp)))
    return sorted(kept + [(float(temp), float(z_offset))])


# @intent:INT-0034 Calibration results live in calibration.ini and override the generated profile
def shift_points(points: Sequence[Point], delta: float) -> list[Point]:
    """Every point moved by ``delta`` mm."""
    return [(t, z + delta) for t, z in points]


# @intent:INT-0034 Calibration results live in calibration.ini and override the generated profile
def is_legacy_absolute(points: Sequence[Point], base_z: float) -> bool:
    """Old ``calibration.ini`` files stored full ``z_offset`` values instead of
    relative thermal offsets zeroed at ``PROBE_Z_OFFSET``. Recognize them so
    existing installations upgrade smoothly."""
    if not points or base_z <= 0.3:
        return False
    return all(z > 0.3 and abs(z - base_z) < abs(z) for _, z in points)


# @intent:INT-0034 Calibration results live in calibration.ini and override the generated profile
def to_relative(points: Sequence[Point], base_z: float) -> list[Point]:
    """Ensure ``points`` are relative offsets from ``base_z`` (converts legacy
    absolute points by subtracting ``base_z``; relative points pass through)."""
    if is_legacy_absolute(points, base_z):
        return shift_points(points, -base_z)
    return list(points)


# @intent:INT-0034 Calibration results live in calibration.ini and override the generated profile
def zero_at(points: Sequence[Point], temp: float) -> list[Point]:
    """Shift ``points`` so the fitted curve evaluates to 0 at ``temp`` °C
    (preserving the probe's thermal drift shape while anchoring it to the
    temperature where ``PROBE_Z_OFFSET`` was calibrated)."""
    curve = OffsetCurve.fit(points)
    if curve is None:
        return [(t, 0.0) for t, _ in points]
    return shift_points(points, -curve.value(temp))


@dataclass(frozen=True)
class OffsetCurve:
    """``delta_z = a + b·(T - t0) + c·(T - t0)²`` over ``[t_min, t_max]``."""
    a: float
    b: float
    c: float
    t0: float
    t_min: float
    t_max: float
    points: int

    # @intent:INT-0034 Calibration results live in calibration.ini and override the generated profile
    @classmethod
    def fit(cls, points: Sequence[Point]) -> OffsetCurve | None:
        """The curve through ``points``, or ``None`` with fewer than two
        or a spread below :data:`MIN_SPREAD_C`."""
        pts = sorted(points)
        if len(pts) < 2:
            return None
        t_min, t_max = pts[0][0], pts[-1][0]
        if t_max - t_min < MIN_SPREAD_C:
            return None
        t0 = sum(t for t, _ in pts) / len(pts)
        xs = [t - t0 for t, _ in pts]
        ys = [z for _, z in pts]
        if len(pts) >= 3:
            coeffs = _least_squares(xs, ys, 2)
            if coeffs is not None:
                return cls(coeffs[0], coeffs[1], coeffs[2], t0, t_min, t_max, len(pts))
        coeffs = _least_squares(xs, ys, 1)
        if coeffs is None:
            return None
        return cls(coeffs[0], coeffs[1], 0.0, t0, t_min, t_max, len(pts))

    # @intent:INT-0034 Calibration results live in calibration.ini and override the generated profile
    def _poly(self, t: float) -> float:
        x = t - self.t0
        return self.a + self.b * x + self.c * x * x

    # @intent:INT-0034 Calibration results live in calibration.ini and override the generated profile
    def _slope(self, t: float) -> float:
        return self.b + 2.0 * self.c * (t - self.t0)

    # @intent:INT-0034 Calibration results live in calibration.ini and override the generated profile
    def value(self, temp: float) -> float:
        """Offset at ``temp`` °C (straight on past the ends)."""
        if temp < self.t_min:
            return self._poly(self.t_min) + self._slope(self.t_min) * (temp - self.t_min)
        if temp > self.t_max:
            return self._poly(self.t_max) + self._slope(self.t_max) * (temp - self.t_max)
        return self._poly(temp)

    # @intent:INT-0034 Calibration results live in calibration.ini and override the generated profile
    def outside_by(self, temp: float) -> float:
        """How far (°C) ``temp`` is outside the measured range (0 inside)."""
        return max(0.0, self.t_min - temp, temp - self.t_max)

    # @intent:INT-0034 Calibration results live in calibration.ini and override the generated profile
    def describe(self) -> str:
        lo, hi = self.value(self.t_min), self.value(self.t_max)
        kind = "parabola" if self.points >= 3 else "line"
        return (f"{kind} through {self.points} points, {self.t_min:.0f} °C: {lo:+.3f} mm … "
                f"{self.t_max:.0f} °C: {hi:+.3f} mm")


# @intent:INT-0034 Calibration results live in calibration.ini and override the generated profile
def _least_squares(xs: Sequence[float], ys: Sequence[float], degree: int) -> list[float] | None:
    """The polynomial coefficients (constant first) of degree ``degree``
    fitted to ``xs``, ``ys``: the normal equations, Gaussian elimination."""
    n = degree + 1
    matrix = [[sum(x ** (i + j) for x in xs) for j in range(n)] + [sum(y * x ** i for x, y in zip(xs, ys))]
              for i in range(n)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(matrix[r][col]))
        if abs(matrix[pivot][col]) < 1e-12:
            return None
        matrix[col], matrix[pivot] = matrix[pivot], matrix[col]
        for row in range(n):
            if row != col:
                factor = matrix[row][col] / matrix[col][col]
                matrix[row] = [a - factor * b for a, b in zip(matrix[row], matrix[col])]
    return [matrix[i][n] / matrix[i][i] for i in range(n)]


__all__ = [
    "EXTRAPOLATION_WARN_C", "MAX_POINTS", "MERGE_WITHIN_C", "MIN_SPREAD_C", "OffsetCurve", "Point", "add_point",
    "format_points", "is_legacy_absolute", "parse_points", "shift_points", "to_relative", "zero_at",
]
