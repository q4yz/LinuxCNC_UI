"""Calibration test prints: valid for the converter, the right size and
pressure advance steps, and the results' math."""
from __future__ import annotations

import math
import re

import pytest

from core.calibration_prints import (AllInOneLayout, PrintSettings, all_in_one, pa_result, pa_tower, settings_from_payload, skew_result,
                                     skew_square)
from core.gcode_converter import convert

PAYLOAD = {
    "axes": [{"id": "x", "position_min": 0, "position_max": 235}, {"id": "y", "position_min": 0, "position_max": 235},
             {"id": "z", "position_max": 250}],
    "tools": [{"id": "e", "type": "extruder", "nozzle_diameter": 0.4, "filament_diameter": 1.75}],
}


def _settings():
    return settings_from_payload(PAYLOAD, 210, 60)


def _xy(lines, extruding=True):
    pts = []
    for line in lines:
        m = re.match(r"G1 X([-\d.]+) Y([-\d.]+) E([-\d.]+)", line)
        if m and extruding:
            pts.append((float(m.group(1)), float(m.group(2))))
    return pts


def test_settings_from_the_profile():
    s = _settings()
    assert (s.nozzle, s.filament, s.layer, s.width, s.centre) == (0.4, 1.75, 0.3, 0.45, (117.5, 117.5))
    assert not s.mesh
    with pytest.raises(ValueError, match="X / Y"):
        settings_from_payload({}, 210, 60)


def test_with_a_bed_mesh_the_test_prints_probe_their_area_on_the_hot_bed():
    s = settings_from_payload({**PAYLOAD, "bed_mesh": {}, "probe": {"pin": "PB7"}}, 210, 60)
    assert s.mesh
    lines = skew_square(s).splitlines()
    assert lines.index("BED_MESH_CALIBRATE ADAPTIVE=1") == lines.index("M190 S60") + 1
    assert convert("\n".join(lines)).text.splitlines()[0] == "; LINUXCNC_UI_PRESTART: home adaptive_mesh bed=60"
    assert "BED_MESH_CALIBRATE" not in skew_square(_settings())


def test_skew_square_is_the_size_asked_and_converts():
    text = skew_square(_settings(), size=100)
    pts = _xy(text.splitlines())
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    # the purge line is at the front; the frame's outer edge is 100 mm (the outer line's centre w/2 inside)
    frame = [(x, y) for x, y in pts if y > 20]
    fx, fy = [p[0] for p in frame], [p[1] for p in frame]
    assert max(fx) - min(fx) == pytest.approx(100 - 0.45, abs=1e-3)
    assert max(fy) - min(fy) == pytest.approx(100 - 0.45, abs=1e-3)
    assert min(xs) >= 0 and max(xs) <= 235 and min(ys) >= 0
    result = convert(text)
    out = result.text
    assert "; LINUXCNC_UI_PRESTART: home" in out and " A" in out and "M109 P210" in out
    assert not re.search(r"^G1 [^;]*E", out, re.M), "E must become A"
    assert not any("unknown" in n.lower() for n in result.notes), result.notes


def test_skew_square_fits_a_small_bed():
    small = PrintSettings(210, 60, x_max=120, y_max=120)
    pts = [p for p in _xy(skew_square(small, size=100).splitlines()) if p[1] > 10]
    assert max(p[0] for p in pts) - min(p[0] for p in pts) < 120 - 2 * 15 + 1e-6


def test_pa_tower_steps_the_advance_and_restores_it():
    text = pa_tower(_settings(), size=60, height=10, start=0.0, factor=0.01, band=1.0, restore=0.04)
    values = [float(v) for v in re.findall(r"SET_PRESSURE_ADVANCE ADVANCE=([\d.]+)", text)]
    assert values[0] == 0.0 and values[-1] == 0.04
    steps = values[1:-1]
    # 33 layers of 0.3 mm: the top (9.9 mm) is in band 9
    assert steps == sorted(steps) and steps[0] == pytest.approx(0.01) and steps[-1] == pytest.approx(0.09)
    out = convert(text).text
    assert "M186 P0.0400" in out or "M186 P0.04" in out


@pytest.mark.parametrize("s", [0.0, 0.004, -0.007])
def test_skew_math_on_a_simulated_machine(s):
    """A machine whose X drifts by s per mm Y prints the square as a
    parallelogram; the measured diagonals give s back."""
    L = 100.0
    A, B, C, D = (0, 0), (L, 0), (L + s * L, L), (s * L, L)
    dist = lambda p, q: math.hypot(p[0] - q[0], p[1] - q[1])
    assert skew_result(dist(A, C), dist(B, D), dist(A, D), printed_with=0.0) == pytest.approx(s, abs=1e-9)
    # printed with a correction f0 already: the residual is s - f0, the new factor s again
    f0 = 0.002
    r = s - f0
    A, B, C, D = (0, 0), (L, 0), (L + r * L, L), (r * L, L)
    assert skew_result(dist(A, C), dist(B, D), dist(A, D), printed_with=f0) == pytest.approx(s, abs=1e-9)


def test_pa_result():
    assert pa_result(0.0, 0.005, 12.5) == 0.0625
    with pytest.raises(ValueError):
        pa_result(0, 0.005, -1)


def test_extrude_test():
    from core.calibration_prints import extrude_test, steps_result

    text = extrude_test(_settings(), length=100, speed=1)
    out = convert(text).text
    assert "G1 A100 F60" in out and "M109 P210" in out and "G1 Z50 F600" in out
    assert steps_result(93.0, 100, 97) == pytest.approx(95.876, abs=1e-3)
    with pytest.raises(ValueError):
        steps_result(93.0, 100, 0)


def test_flow_cube_single_wall():
    from core.calibration_prints import flow_cube, flow_result

    text = flow_cube(_settings(), size=30, height=6)
    assert "flow cube 30 mm, wall 0.45 mm" in text
    layer_lines = text.split("; layer 2/")[1]
    assert len(re.findall(r"^G1 X", layer_lines.split("; layer 3/")[0], re.M)) == 4  # one loop
    assert not convert(text).notes or not any("unknown" in n.lower() for n in convert(text).notes)
    assert flow_result(100, 0.45, 0.50) == 90.0 and flow_result(95, 0.45, 0.45) == 95.0


def test_first_layer_patches_stay_on_the_bed():
    from core.calibration_prints import first_layer_patches, first_layer_result

    text = first_layer_patches(_settings(), size=25)
    assert text.count("; patch ") == 5 and "G1 Z0.300" in text
    assert "G1 Z0.600" not in text  # one layer only
    pts = _xy(text.splitlines())
    assert min(p[0] for p in pts) >= 0 and max(p[0] for p in pts) <= 235 and max(p[1] for p in pts) <= 235
    assert first_layer_result(1.20, 0.05) == 1.15 and first_layer_result(0.0, -0.1) == 0.1


def test_retraction_tower_grows_the_retraction():
    from core.calibration_prints import retraction_result, retraction_tower

    text = retraction_tower(_settings(), start=0.5, factor=0.1, height=6, speed=30)
    assert re.search(r"^G1 E-[\d.]+ F1800", text, re.M), "retractions at the card's speed"
    layers = re.findall(r"; layer \d+/\d+, retraction ([\d.]+) mm", text)
    values = [float(v) for v in layers]
    assert values[1] == 0.5 and values[-1] == pytest.approx(1.1)  # top layer 6.0 mm: band 6
    assert values == sorted(values[:1]) + sorted(values[1:])
    # every unretract matches the retract before it: no filament gained or lost
    body = text.split("; layer 1/")[1].split("G1 E-1.6")[0]  # up to the end's final retraction
    total = sum(float(v) for v in re.findall(r"^G1 E(-?[\d.]+) F\d+$", body, re.M))
    assert total == pytest.approx(0.8, abs=1e-6)  # only the purge line's retraction is undone in here
    assert not any("unknown" in n.lower() for n in convert(text).notes)
    assert retraction_result(0.5, 0.1, 3.2) == 0.82


@pytest.mark.parametrize("size", [60, 100, 150])
def test_all_in_one_parts_fit_inside_the_frame_apart(size):
    s = _settings()
    lay = AllInOneLayout.for_settings(s, size)
    cx, cy = s.centre
    inner = lay.frame / 2 - 4 * s.width - 2 * s.width  # the frame's perimeters, a gap
    brim = 4 * s.width
    boxes = {
        "pa": (lay.pa_centre, lay.pa_size / 2 + brim), "cube": (lay.cube_centre, lay.cube_size / 2 + brim),
        "patch": (lay.patch_centre, lay.patch_size / 2),
        "pillar1": (lay.pillars[0], lay.pillar_size / 2), "pillar2": (lay.pillars[1], lay.pillar_size / 2),
        "tab": ((cx - inner + min(12.0, lay.frame / 6) / 2, cy - inner + min(12.0, lay.frame / 6) / 2),
                min(12.0, lay.frame / 6) / 2),
    }
    for name, ((x, y), half) in boxes.items():
        assert abs(x - cx) + 0 <= inner - half + 1e-6 and abs(y - cy) <= inner - half + 1e-6, name
    names = list(boxes)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            (ax, ay), ah = boxes[a]
            (bx, by), bh = boxes[b]
            assert abs(ax - bx) >= ah + bh or abs(ay - by) >= ah + bh, (a, b)


def test_all_in_one_switches_pressure_advance_per_object_and_converts():
    text = all_in_one(_settings(), pa_start=0.0, pa_factor=0.005, pa_fixed=0.02, retract_start=0.5,
                      retract_factor=0.1, retract_speed=30)
    lines = text.splitlines()
    layer = lines.index("; layer 41/100")  # z 12.3 mm
    block = lines[layer:lines.index("; layer 42/100")]
    pa = [line for line in block if line.startswith("SET_PRESSURE_ADVANCE")]
    assert pa == ["SET_PRESSURE_ADVANCE ADVANCE=0.0200", "SET_PRESSURE_ADVANCE ADVANCE=0.0600"]
    # each switch after a retracted travel, before the unretraction
    for line in pa:
        k = block.index(line)
        assert block[k - 1].startswith("G0 ") and block[k + 1].startswith("G1 E") and "E-" not in block[k + 1]
    assert "G1 E-1.700 F1800" in block  # 0.5 + 0.1 × 12 between the pillars only
    assert sum(line.startswith("G1 E-") for line in block) >= 2
    out = convert(text).text
    assert "M186 P0.06" in out or "M186 P0.0600" in out
