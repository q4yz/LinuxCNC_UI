"""Is the bed empty? — one camera picture against pictures of the empty bed.

Pure geometry and arithmetic (numpy): no camera, no files, no machine.

The camera is fixed, the bed is a flat rectangle that may stand at any
height. The operator marks its four corners in a picture of the empty bed
(a :class:`Reference`); a machine whose bed moves in Z gets two or more,
with the bed low and high.

* **Where is the bed?** A plane moving along Z keeps a known projection:
  the corners as homogeneous camera points move by one common vector
  (:func:`between`), so two references give the outline at every height
  between them. The outline that fits the picture best — bed colour just
  inside it, something else just outside — is taken.
* **What lies on it?** The bed is straightened to a square grid and
  compared with the empty one, after evening out the brightness. A spot is
  foreign when it looks neither like the same spot of the empty bed nor
  like the bed's main colour nearby. The largest connected patch decides.

It answers "cannot tell" (:attr:`Result.clear` is ``None``) rather than
guess: too dark, no outline that fits.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

#: The straightened bed: GRID x GRID cells (a 220 mm bed: 1.7 mm each).
GRID = 128
#: Cells left out along the edge (clips, a slightly wrong corner).
MARGIN = 4
#: Outlines tried between two references.
STEPS = 40
#: How different a spot may be: brightness, colour (0 ... 1).
TOLERANCE = (0.17, 0.09)
#: The outline fits when this part of its inner edge looks like the bed.
MIN_FIT = 0.6
#: A step in brightness or colour that counts fully as the bed's edge.
EDGE = 0.08
#: More of the bed than this looking different in scattered spots: this is
#: not a picture of the bed (moved camera, a broken picture).
MAX_SCATTERED_PERCENT = 10.0
#: Darker than this no difference is reliable (mean brightness).
MIN_BRIGHTNESS = 0.06

Point = tuple[float, float]


@dataclass(frozen=True)
class Reference:
    """The empty bed: a picture (H x W x 3, 0 ... 1), the bed's corners in
    order around it, and an area to ignore (x0, y0, x1, y1), all in parts of
    the picture's width / height."""

    image: np.ndarray
    corners: tuple[Point, Point, Point, Point]
    hidden: tuple[float, float, float, float] | None = None


@dataclass(frozen=True)
class Result:
    clear: bool | None  # None: cannot tell
    reason: str
    size_percent: float = 0.0  # the largest patch, percent of the bed
    outline: tuple[Point, ...] = ()  # the bed as found
    patch: tuple[Point, ...] = ()  # around the largest patch


# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def order_corners(corners: Sequence[Point], like: Sequence[Point] | None = None) -> tuple[Point, Point, Point, Point]:
    """Around the bed, starting at the same corner as ``like`` (another
    reference's), else at the top left. Raises ``ValueError`` when the four
    points are not the corners of a convex area."""
    points = [(float(x), float(y)) for x, y in corners]
    if len(points) != 4:
        raise ValueError("the bed has four corners")
    cx, cy = (sum(p[i] for p in points) / 4 for i in (0, 1))
    points.sort(key=lambda p: np.arctan2(p[1] - cy, p[0] - cx))
    turns = []
    for i in range(4):
        (ax, ay), (bx, by), (px, py) = points[i], points[(i + 1) % 4], points[(i + 2) % 4]
        turns.append((bx - ax) * (py - by) - (by - ay) * (px - bx))
    if min(turns) <= 1e-4:
        raise ValueError("mark the four corners of the bed, not three points on a line")
    rotations = [points[i:] + points[:i] for i in range(4)]
    if like is None:
        best = min(rotations, key=lambda r: r[0][0] + r[0][1])
    else:
        best = min(rotations, key=lambda r: sum((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 for a, b in zip(r, like)))
    return best[0], best[1], best[2], best[3]


# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def _homography(corners: np.ndarray) -> np.ndarray:
    """Unit square -> ``corners``."""
    rows, rhs = [], []
    for (u, v), (x, y) in zip(((0, 0), (1, 0), (1, 1), (0, 1)), corners):
        rows += [[u, v, 1, 0, 0, 0, -u * x, -v * x], [0, 0, 0, u, v, 1, -u * y, -v * y]]
        rhs += [x, y]
    return np.append(np.linalg.solve(np.array(rows, float), np.array(rhs, float)), 1.0).reshape(3, 3)


# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def between(low: np.ndarray, high: np.ndarray, part: float) -> np.ndarray:
    """The corners with the bed ``part`` of the way from ``low`` to ``high``.

    Homogeneous corner points of a moving plane differ by the same vector;
    the unknown scale between the two pictures follows from that."""
    square = np.array(((0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)), float)
    a, b = square @ _homography(low).T, square @ _homography(high).T
    da, db = a - a.mean(axis=0), b - b.mean(axis=0)
    scale = float((da * db).sum() / (db * db).sum())
    points = a * (1 - part) + b * scale * part
    return points[:, :2] / points[:, 2:]


# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def _sample(image: np.ndarray, corners: np.ndarray, u: np.ndarray, v: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The colours at bed positions ``u``, ``v`` and where they are in the
    picture (parts of it); NaN outside the picture."""
    points = np.stack([u, v, np.ones_like(u)], axis=-1) @ _homography(corners).T
    xy = points[..., :2] / points[..., 2:]
    h, w = image.shape[:2]
    x, y = np.floor(xy[..., 0] * w), np.floor(xy[..., 1] * h)
    inside = (x >= 0) & (y >= 0) & (x < w) & (y < h) & (points[..., 2] > 0)
    out = image[np.clip(y, 0, h - 1).astype(int), np.clip(x, 0, w - 1).astype(int)].astype(float)
    out[~inside] = np.nan
    return out, xy


# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def _grid() -> tuple[np.ndarray, np.ndarray]:
    at = (np.arange(GRID) + 0.5) / GRID
    u, v = np.meshgrid(at, at)
    return u, v


# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def _ring(distance: float) -> tuple[np.ndarray, np.ndarray]:
    """Positions along the bed's edge, ``distance`` inside it (- outside)."""
    t = np.linspace(0.04, 0.96, 40)
    near, far = np.full_like(t, distance), np.full_like(t, 1 - distance)
    return np.concatenate([t, far, t, near]), np.concatenate([near, t, far, t])


# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def _different(a: np.ndarray, b: np.ndarray, tolerance: tuple[float, float]) -> np.ndarray:
    """Per spot: more different than allowed, in brightness or in colour."""
    d = a - b
    brightness = d.mean(axis=-1)
    colour = np.abs(d - brightness[..., None]).max(axis=-1)
    return (np.abs(brightness) > tolerance[0]) | (colour > tolerance[1])


# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def _distance(a: np.ndarray, b: np.ndarray, full: float) -> float:
    """Mean difference, each spot counted from 0 to 1 (``full`` or more)."""
    return float(np.nanmean(np.clip(np.abs(a - b).max(axis=-1) / full, 0, 1)))


# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def _largest_patch(foreign: np.ndarray) -> np.ndarray:
    """The largest connected patch of ``foreign`` (same shape, bool)."""
    left = foreign.copy()
    best = np.zeros_like(foreign)
    best_size = 0
    rows, cols = foreign.shape
    for start in zip(*np.nonzero(foreign)):
        if not left[start]:
            continue
        left[start] = False
        stack, cells = [start], []
        while stack:
            r, c = stack.pop()
            cells.append((r, c))
            for nr, nc in ((r + 1, c), (r - 1, c), (r, c + 1), (r, c - 1)):
                if 0 <= nr < rows and 0 <= nc < cols and left[nr, nc]:
                    left[nr, nc] = False
                    stack.append((nr, nc))
        if len(cells) > best_size:
            best_size = len(cells)
            best = np.zeros_like(foreign)
            best[tuple(np.array(cells).T)] = True
    return best


# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def _near(values: np.ndarray, reach: int) -> list[np.ndarray]:
    """``values`` shifted by up to ``reach`` cells each way (edges repeated)."""
    padded = np.pad(values, ((reach, reach), (reach, reach), (0, 0)), mode="edge")
    n, m = values.shape[:2]
    return [padded[r:r + n, c:c + m] for r in range(2 * reach + 1) for c in range(2 * reach + 1)]


# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def _outlines(references: Sequence[Reference]) -> list[tuple[np.ndarray, Reference]]:
    """Every outline to try, with the reference nearest to it."""
    refs = sorted(references, key=lambda r: _area(np.array(r.corners)))
    if len(refs) == 1:
        return [(np.array(refs[0].corners, float), refs[0])]
    out: list[tuple[np.ndarray, Reference]] = []
    for k, (a, b) in enumerate(zip(refs, refs[1:])):
        # a little past the lowest and the highest picture
        first = -0.1 if k == 0 else 0.0
        last = 1.1 if k == len(refs) - 2 else 1.0
        for part in np.arange(round(first * STEPS), round(last * STEPS) + 1) / STEPS:
            corners = between(np.array(a.corners, float), np.array(b.corners, float), float(part))
            out.append((corners, a if part < 0.5 else b))
    return out


# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def _area(corners: np.ndarray) -> float:
    x, y = corners[:, 0], corners[:, 1]
    return float(abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) / 2)


# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def compare(image: np.ndarray, references: Sequence[Reference], min_percent: float = 0.25,
            strictness: float = 1.0) -> Result:
    """Does anything of at least ``min_percent`` of the bed lie on it?
    ``strictness`` above 1 accepts less difference."""
    if not references:
        return Result(None, "there is no picture of the empty bed yet")
    if float(image.mean()) < MIN_BRIGHTNESS:
        return Result(None, "the picture is too dark")
    tolerance = (TOLERANCE[0] / strictness, TOLERANCE[1] / strictness)
    u, v = _grid()
    best: tuple[float, float, np.ndarray, Reference, np.ndarray] | None = None
    empties: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    for corners, ref in _outlines(references):
        if id(ref) not in empties:
            empty, _ = _sample(ref.image, np.array(ref.corners, float), u, v)
            inner, _ = _sample(ref.image, np.array(ref.corners, float), *_ring(0.03))
            empties[id(ref)] = empty, inner
        empty, inner_ref = empties[id(ref)]
        # a coarse look is enough to even out the brightness and to compare
        now, _ = _sample(image, corners, u[::4, ::4], v[::4, ::4])
        gain = _gain(now, empty[::4, ::4])
        inner, inner_at = _sample(image, corners, *_ring(0.03))
        outer, _ = _sample(image, corners, *_ring(-0.04))
        seen = ~np.isnan(inner[:, 0]) & ~np.isnan(inner_ref[:, 0]) & ~_in_hidden(inner_at, ref)
        if seen.sum() < 20:
            continue
        inside = 1 - _different(inner[seen] / gain, inner_ref[seen], TOLERANCE).mean()
        # Soft measures place the outline: like the bed inside its edge and
        # all over it, an edge there (outside the picture counts as one).
        alike = 1 - _distance(inner[seen] / gain, inner_ref[seen], TOLERANCE[0])
        edge = _distance(np.nan_to_num(outer, nan=9.0)[seen] / gain, inner[seen] / gain, EDGE)
        inner_all = _distance(now / gain, empty[::4, ::4], TOLERANCE[0])
        score = alike + edge - float(inner_all)
        if best is None or score > best[0]:
            best = score, float(inside), corners, ref, gain
    if best is None:
        return Result(None, "the bed is not in the picture")
    _, inside, corners, ref, gain = best
    outline = tuple((float(x), float(y)) for x, y in corners)
    if inside < MIN_FIT:
        return Result(None, "the bed was not found in the picture (covered, moved camera, or other light?)",
                      outline=outline)

    now, at = _sample(image, corners, u, v)
    now = now / gain
    empty = empties[id(ref)][0]
    main = np.nanmedian(empty.reshape(-1, 3), axis=0)
    foreign = _different(now, main, tolerance)
    for shifted in _near(empty, 2):
        foreign &= _different(now, shifted, tolerance) & ~np.isnan(shifted[..., 0])
    foreign &= ~np.isnan(now[..., 0]) & ~_in_hidden(at, ref)
    foreign[:MARGIN] = foreign[-MARGIN:] = False
    foreign[:, :MARGIN] = foreign[:, -MARGIN:] = False
    patch = _largest_patch(foreign)
    size = 100.0 * float(patch.sum()) / foreign.size
    if size < min_percent and 100.0 * float(foreign.mean()) > MAX_SCATTERED_PERCENT:
        return Result(None, "the picture does not look like the bed (moved or disturbed camera?)", outline=outline)
    if size < min_percent:
        return Result(True, "the bed is empty", size, outline)
    rows, cols = np.nonzero(patch)
    box = np.array(((cols.min(), rows.min()), (cols.max() + 1, rows.min()),
                    (cols.max() + 1, rows.max() + 1), (cols.min(), rows.max() + 1)), float) / GRID
    around = np.column_stack([box, np.ones(4)]) @ _homography(corners).T
    return Result(False, "something is on the bed", size, outline,
                  tuple((float(x / w), float(y / w)) for x, y, w in around))


# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def _gain(now: np.ndarray, empty: np.ndarray) -> np.ndarray:
    """How much brighter (per colour) the picture is than the empty bed's;
    limited, so a cover over the whole bed is not evened out to look empty."""
    ratio = np.nanmedian(((now + 0.02) / (empty + 0.02)).reshape(-1, 3), axis=0)
    if not np.isfinite(ratio).all():
        return np.ones(3)
    overall = float(np.clip(np.median(ratio), 0.4, 2.5))
    return overall * np.clip(ratio / overall, 0.88, 1.14)


# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def _in_hidden(at: np.ndarray, ref: Reference) -> np.ndarray:
    if ref.hidden is None:
        return np.zeros(at.shape[:-1], bool)
    x0, y0, x1, y1 = ref.hidden
    return (at[..., 0] >= x0) & (at[..., 0] <= x1) & (at[..., 1] >= y0) & (at[..., 1] <= y1)


__all__ = ["Reference", "Result", "between", "compare", "order_corners"]
