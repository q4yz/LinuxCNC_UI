"""The probe's z_offset over the bed temperature (``core.probe_temperature``)."""
from __future__ import annotations

import pytest
from core.calibration_file import overlay_payload
from core.probe_temperature import (
    OffsetCurve,
    add_point,
    format_points,
    parse_points,
    shift_points,
)


def test_points_round_trip_and_skip_garbage():
    points = parse_points("45:1.251 21.5:1.234 bad 55:x 60")
    assert points == [(21.5, 1.234), (45.0, 1.251)]
    assert format_points(points) == "21.5:1.2340 45.0:1.2510"
    assert parse_points(None) == [] and parse_points("") == []


def test_a_point_near_an_existing_one_replaces_it():
    points = add_point([(22.0, 1.20), (45.0, 1.25)], 46.5, 1.26)
    assert points == [(22.0, 1.20), (46.5, 1.26)]
    assert add_point(points, 55.0, 1.28) == [(22.0, 1.20), (46.5, 1.26), (55.0, 1.28)]


def test_one_point_or_too_little_spread_is_no_curve():
    assert OffsetCurve.fit([(22.0, 1.2)]) is None
    assert OffsetCurve.fit([(22.0, 1.2), (25.0, 1.21)]) is None


def test_two_points_a_straight_line():
    curve = OffsetCurve.fit([(20.0, 1.20), (60.0, 1.28)])
    assert curve.value(40.0) == pytest.approx(1.24)
    assert curve.value(80.0) == pytest.approx(1.32)        # straight on past the end
    assert curve.outside_by(80.0) == pytest.approx(20.0) and curve.outside_by(30.0) == 0.0


def test_three_points_the_parabola_through_them():
    def true(t):
        return 1.2 + 0.001 * (t - 20) + 0.00002 * (t - 20) ** 2

    points = [(t, true(t)) for t in (22.0, 45.0, 55.0)]
    curve = OffsetCurve.fit(points)
    for t in (22.0, 30.0, 45.0, 50.0, 55.0):
        assert curve.value(t) == pytest.approx(true(t), abs=1e-9)
    # past the end: the tangent, not the parabola's bend
    slope = 0.001 + 2 * 0.00002 * (55 - 20)
    assert curve.value(65.0) == pytest.approx(true(55.0) + slope * 10, abs=1e-9)
    assert "parabola through 3 points" in curve.describe()


def test_more_points_a_least_squares_fit():
    points = [(20.0, 1.200), (30.0, 1.212), (40.0, 1.219), (50.0, 1.231), (60.0, 1.240)]
    curve = OffsetCurve.fit(points)
    assert all(abs(curve.value(t) - z) < 0.003 for t, z in points)


def test_a_first_layer_correction_moves_the_whole_curve():
    assert shift_points([(20.0, 1.2), (50.0, 1.25)], -0.05) == [(20.0, pytest.approx(1.15)), (50.0, pytest.approx(1.20))]


def test_the_points_reach_the_payload():
    payload = {"probe": {"z_offset": 1.0}}
    out = overlay_payload(payload, {"PROBE_Z_OFFSET": "1.25", "PROBE_Z_OFFSET_TEMPS": "55:1.28 22:1.2"})
    assert out["probe"] == {"z_offset": 1.25, "z_offset_temps": [[22.0, 1.2], [55.0, 1.28]]}
    assert overlay_payload({}, {"PROBE_Z_OFFSET_TEMPS": "22:1.2"}) == {}   # no probe: nothing
