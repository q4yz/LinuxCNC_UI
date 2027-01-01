"""``services.vision.bed_compare`` on rendered pictures: a camera looking
down at a bed that stands at any height, with a print on it or not."""
from __future__ import annotations

import numpy as np
import pytest

from services.vision.bed_compare import Reference, between, compare, order_corners

W, H = 480, 360
BED = 220.0
DARK, GREY, GOLD = (0.13, 0.13, 0.15), (0.42, 0.42, 0.44), (0.62, 0.48, 0.22)


class Camera:
    """A pinhole camera at the machine's front corner, looking at the bed."""

    def __init__(self) -> None:
        eye, target = np.array((60.0, -260.0, 330.0)), np.array((115.0, 110.0, -90.0))
        forward = (target - eye) / np.linalg.norm(target - eye)
        right = np.cross(forward, (0, 0, 1.0))
        right /= np.linalg.norm(right)
        self.eye, self.axes = eye, np.stack([right, np.cross(forward, right), forward])
        self.focal = 330.0

    def project(self, points) -> np.ndarray:
        p = (np.asarray(points, float) - self.eye) @ self.axes.T
        return p[..., :2] / p[..., 2:] * self.focal + (W / 2, H / 2)

    def rays(self) -> np.ndarray:
        x, y = np.meshgrid(np.arange(W) + 0.5, np.arange(H) + 0.5)
        d = np.stack([(x - W / 2) / self.focal, (y - H / 2) / self.focal, np.ones_like(x)], -1)
        return d @ self.axes


CAMERA = Camera()


def corners(z: float):
    at = CAMERA.project([(0, 0, z), (BED, 0, z), (BED, BED, z), (0, BED, z)]) / (W, H)
    return order_corners([(float(x), float(y)) for x, y in at])


def picture(z=0.0, bed=DARK, part=None, colour=(0.8, 0.1, 0.1), light=1.0, tint=(1, 1, 1), shade=0.0, head=False,
            seed=1):
    """``part`` = (x, y, width, depth, height) on the bed at height ``z``."""
    rays = CAMERA.rays()
    image = np.empty((H, W, 3))
    image[:] = (0.3, 0.33, 0.36)  # the frame behind the bed
    image[::24] = (0.5, 0.5, 0.5)

    def plane(height, x0, y0, x1, y1, paint):
        t = (height - CAMERA.eye[2]) / rays[..., 2]
        p = CAMERA.eye + rays * t[..., None]
        inside = (t > 0) & (p[..., 0] >= x0) & (p[..., 0] <= x1) & (p[..., 1] >= y0) & (p[..., 1] <= y1)
        image[inside] = paint(p[inside]) if callable(paint) else paint

    def surface(p):
        c = np.tile(np.array(bed, float), (len(p), 1))
        logo = (abs(p[:, 0] - 110) < 35) & (abs(p[:, 1] - 25) < 6)  # printed on the sheet
        c[logo] = np.array(bed) + 0.3
        return c * (1 - shade * p[:, :1] / BED)

    plane(z, 0, 0, BED, BED, surface)
    if part:
        x, y, w, d, tall = part
        for level in np.linspace(z, z + tall, 12):  # stacked slices: its sides show too
            plane(level, x, y, x + w, y + d, colour)
    if head:
        image[0:70, 330:430] = (0.05, 0.05, 0.05)
    image = image * light * np.array(tint)
    return np.clip(image + np.random.default_rng(seed).normal(0, 0.012, image.shape), 0, 1)


def reference(z, **kw):
    return Reference(picture(z, seed=7, **kw), corners(z))


@pytest.mark.parametrize("part", [0.0, 0.3, 0.5, 0.8, 1.0, 1.1])
def test_two_references_give_the_outline_at_every_height(part):
    low, high = -200.0, 0.0
    expected = np.array(corners(low + part * (high - low)))
    got = between(np.array(corners(low)), np.array(corners(high)), 0.0)
    assert np.allclose(got, corners(low))
    # the way between them is not even in mm: the outline must be somewhere on it
    ways = [between(np.array(corners(low)), np.array(corners(high)), s) for s in np.linspace(-0.2, 1.2, 1401)]
    assert min(np.abs(way - expected).max() for way in ways) < 1e-3


@pytest.mark.parametrize("bed", [DARK, GREY, GOLD])
@pytest.mark.parametrize("z", [-200.0, -140.0, -95.0, -30.0, 0.0])
def test_the_empty_bed_is_empty_at_any_height(bed, z):
    refs = [reference(-200, bed=bed), reference(0, bed=bed)]
    result = compare(picture(z, bed=bed), refs)
    assert result.clear is True, result
    assert np.abs(np.array(result.outline) - np.array(corners(z))).max() < 0.02


@pytest.mark.parametrize("bed", [DARK, GREY, GOLD])
@pytest.mark.parametrize("z", [-180.0, -77.0, 0.0])
@pytest.mark.parametrize("part", [(100, 100, 20, 20, 5), (20, 150, 15, 15, 30), (60, 60, 100, 90, 60)])
def test_a_part_on_the_bed_is_seen_at_any_height(bed, z, part):
    refs = [reference(-200, bed=bed), reference(0, bed=bed)]
    result = compare(picture(z, bed=bed, part=part), refs)
    assert result.clear is False, result
    middle = CAMERA.project((part[0] + part[2] / 2, part[1] + part[3] / 2, z + part[4] / 2)) / (W, H)
    xs, ys = zip(*result.patch)
    assert min(xs) - 0.03 < middle[0] < max(xs) + 0.03 and min(ys) - 0.03 < middle[1] < max(ys) + 0.03


@pytest.mark.parametrize("light, tint, shade", [(0.7, (1, 1, 1), 0), (1.4, (1, 1, 1), 0), (1, (1.06, 1, 0.94), 0),
                                                (1, (1, 1, 1), 0.2)])
def test_other_light_is_not_an_object_and_hides_none(light, tint, shade):
    refs = [reference(-200, bed=GREY), reference(0, bed=GREY)]
    kw = dict(bed=GREY, light=light, tint=tint, shade=shade)
    assert compare(picture(-60, **kw), refs).clear is True
    assert compare(picture(-60, part=(100, 100, 20, 20, 10), **kw), refs).clear is False


def test_one_reference_for_a_bed_that_keeps_its_height():
    assert compare(picture(0), [reference(0)]).clear is True
    assert compare(picture(0, part=(100, 100, 20, 20, 5)), [reference(0)]).clear is False


def test_the_head_in_the_picture_is_ignored_where_it_was_marked():
    ref = Reference(picture(0), corners(0), hidden=(330 / W, 0, 430 / W, 72 / H))
    assert compare(picture(0, head=True), [ref]).clear is True
    assert compare(picture(0, head=True, part=(60, 60, 30, 30, 10)), [ref]).clear is False


def test_it_says_when_it_cannot_tell():
    refs = [reference(-200), reference(0)]
    assert compare(picture(0) * 0.05, refs).clear is None  # lights off
    assert compare(picture(0), []).clear is None
    moved = np.random.default_rng(3).uniform(0.2, 0.9, (H, W, 3))
    assert compare(moved, refs).clear is not True


def test_a_covered_bed_never_counts_as_empty():
    refs = [reference(-200), reference(0)]
    for colour in ((0.9, 0.9, 0.9), (0.8, 0.1, 0.1), (0.1, 0.3, 0.8)):
        assert compare(picture(-50, part=(2, 2, 216, 216, 10), colour=colour), refs).clear is not True


def test_a_part_in_the_colour_of_the_bed_is_the_known_limit():
    refs = [reference(0)]
    assert compare(picture(0, part=(100, 100, 20, 20, 0.2), colour=DARK), refs).clear is True


def test_corners_in_any_order_and_nonsense_refused():
    quad = corners(0)
    assert order_corners([quad[2], quad[0], quad[3], quad[1]]) == quad
    near = [(x + 0.02, y + 0.03) for x, y in quad]
    assert order_corners([near[1], near[3], near[0], near[2]], like=quad) == tuple(near)
    with pytest.raises(ValueError):
        order_corners([(0, 0), (0.5, 0.5), (1, 1), (0.2, 0.2)])
