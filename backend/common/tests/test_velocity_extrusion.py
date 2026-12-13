"""Velocity extrusion in the converter: printing moves without A, the
extrusion per mm of path as M67 E0 Q (core.velocity_extrusion)."""
from __future__ import annotations

import math

import pytest

from core.gcode_converter import convert
from core.velocity_extrusion import VE_MARKER


def _lines(src: str) -> list[str]:
    # merge_moves off: these check each move's own ratio (tests/test_path_merge.py)
    return [l.split(";")[0].strip() for l in convert(src, velocity_extrusion=True, merge_moves=False).text.splitlines()
            if l.split(";")[0].strip()]


def _q(line: str) -> float:
    return float(line.split("Q")[1])


def test_off_by_default_and_marked_when_on():
    plain = convert("M83\nG1 X1 Y0 E1\n").text
    assert "M67" not in plain and "G1 X1 Y0 A1" in plain
    on = convert("M83\nG1 X1 Y0 E1\n", velocity_extrusion=True).text.splitlines()
    assert VE_MARKER in on and any(l.startswith("M68 E0 Q0") for l in on)


def test_a_printing_move_has_no_a_and_its_ratio_first():
    out = _lines("G90\nM83\nG1 X0 Y0\nG1 X10 Y0 E0.5 F1500\nG1 X20 Y0 E0.5\n")
    i = out.index("G1 X10 Y0 F1500")
    assert out[i - 1].startswith("M67 E0") and _q(out[i - 1]) == pytest.approx(0.05)
    assert out[i + 1] == "G1 X20 Y0"  # same ratio: no new M67
    assert not any("A" in l.split()[1:2][0] for l in out if l.startswith("G1") and len(l.split()) > 1)


def test_3d_length_and_arcs():
    out = _lines("G90\nM83\nG1 X0 Y0 Z0\nG1 X3 Y0 Z4 E1\n")
    assert _q(out[out.index("G1 X3 Y0 Z4") - 1]) == pytest.approx(0.2)  # 1 mm over 5 mm
    out = _lines("G90\nM83\nG1 X0 Y0\nG2 X10 Y0 I5 J0 E1\n")   # half circle r 5, clockwise over the top
    assert _q(out[out.index("G2 X10 Y0 I5 J0") - 1]) == pytest.approx(1 / (5 * math.pi), rel=1e-4)
    out = _lines("G90\nM83\nG1 X0 Y0\nG3 X0 Y0 I5 J0 E1\n")    # a full circle
    assert _q(out[out.index("G3 X0 Y0 I5 J0") - 1]) == pytest.approx(1 / (10 * math.pi), rel=1e-4)
    out = _lines("G90\nM83\nG1 X0 Y0\nG2 X10 Y0 R5 E1\n")      # R form, a half circle
    assert _q(out[out.index("G2 X10 Y0 R5") - 1]) == pytest.approx(1 / (5 * math.pi), rel=1e-4)


def test_wipes_are_negative_and_never_a():
    out = _lines("G90\nM83\nG1 X0 Y0\nG1 X10 Y0 E1\nG1 X12 Y0 E-0.2\n")
    i = out.index("G1 X12 Y0")
    assert _q(out[i - 1]) == pytest.approx(-0.1)


def test_q0_before_travel_retract_and_the_end():
    out = _lines("G90\nM83\nG1 X0 Y0\nG1 X10 Y0 E0.5\nG1 E-0.8 F2400\nG1 X30 Y30 F9000\nG1 Z0.6\nM600\n")
    assert out[out.index("G1 A-0.8 F2400") - 1] == "M67 E0 Q0"   # a pure A move: the ratio 0 first
    out = _lines("G90\nM83\nG1 X0 Y0\nG1 X10 Y0 E0.5\nG1 X30 Y30 F9000\n")
    assert out[out.index("G1 X30 Y30 F9000") - 1] == "M67 E0 Q0"   # travel
    out = _lines("G90\nM83\nG1 X0 Y0\nG1 X10 Y0 E0.5\n")
    assert out[-2] == "M67 E0 Q0" and out[-1].startswith("M2")     # the end (added M2)
    out = _lines("G90\nM83\nG1 X0 Y0\nG1 X10 Y0 E0.5\nM600\n")
    assert out[out.index("M600") - 1] == "M67 E0 Q0"
    out = _lines("G90\nM83\nG1 X0 Y0\nG1 X10 Y0 E0.5\nM2\n")
    assert out[-2] == "M67 E0 Q0" and out[-1] == "M2"


def test_g0_with_e_extrudes_as_g1():
    out = _lines("G90\nM83\nG1 X0 Y0\nG0 X10 Y0 E0.5\n")
    assert "G1 X10 Y0" in out


def test_unknown_start_keeps_a_and_relative_moves_use_their_deltas():
    out = _lines("M83\nG1 X10 Y0 E0.5\n")            # absolute, start unknown: A as before
    assert any(l.startswith("G1 X10 Y0 A") for l in out)
    out = _lines("G91\nG1 X10 Y0 E0.5\n")            # relative: the delta is the length
    assert _q(out[out.index("G1 X10 Y0") - 1]) == pytest.approx(0.05)


def test_excluded_objects_keep_the_ratio_in_step():
    src = ("G90\nM83\nG1 X0 Y0\nEXCLUDE_OBJECT_START NAME=a\nG1 X10 Y0 E0.5\nG1 X10 Y10 E0.5\n"
           "EXCLUDE_OBJECT_END NAME=a\nG1 X20 Y20 E1\n")
    text = convert(src, velocity_extrusion=True).text.splitlines()
    skip = text[text.index(next(l for l in text if l.startswith("o<exclude_1> if"))) + 1:
                text.index("o<exclude_1> else")]
    body = text[text.index("o<exclude_1> else") + 1: text.index("o<exclude_1> endif")]
    q = lambda part: [l.split(";")[0].strip() for l in part if l.startswith("M67")]
    # skipped or printed: LinuxCNC ends on the same ratio (the skip branch
    # zeroes it for its travel, then sets the last one, nothing between)
    assert q(skip)[-1] == q(body)[-1]
    assert q(skip) == ["M67 E0 Q0", q(body)[-1]]


def _extruded(out: list[str]) -> float:
    """The filament LinuxCNC extrudes: each move's length x the ratio then."""
    q, x, y, total = 0.0, 0.0, 0.0, 0.0
    for line in out:
        if line.startswith("M67"):
            q = _q(line)
        elif line.startswith("G1"):
            words = {w[0]: float(w[1:]) for w in line.split()[1:] if w[0] in "XY"}
            nx, ny = words.get("X", x), words.get("Y", y)
            total += q * math.hypot(nx - x, ny - y)
            x, y = nx, ny
    return total


def test_small_ratio_changes_write_no_m67_and_the_filament_stays():
    # a slicer's rounding: 0.04 mm/mm ± 0.6 %, lines 0.58 mm (not merged: _lines)
    ratios = [0.04 * (1 + 0.006 * ((-1) ** k)) for k in range(40)]
    src = "G90\nM83\nG1 X0 Y0\n" + "".join(
        f"G1 X{0.5 * (k + 1):.1f} Y{(k % 2) * 0.3:.1f} E{r * math.hypot(0.5, 0.3):.5f}\n" for k, r in enumerate(ratios))
    out = _lines(src)
    assert len([l for l in out if l.startswith("M67")]) < 10
    slicer = sum(float(l.split("E")[1]) for l in src.splitlines() if " E" in l)
    assert _extruded(out) == pytest.approx(slicer, abs=0.006)


def test_a_real_line_width_change_writes_the_exact_ratio():
    out = _lines("G90\nM83\nG1 X0 Y0\nG1 X10 Y0 E0.4\nG1 X20 Y0 E0.5\n")
    assert [_q(l) for l in out if l.startswith("M67 E0") and _q(l)][-1] == pytest.approx(0.05)


def test_the_drift_is_bounded_over_a_long_run():
    # every move 1.5 % under the first ratio: kept only while the drift allows
    src = "G90\nM83\nG1 X0 Y0\nG1 X10 Y0 E0.4\n" + "".join(
        f"G1 X{10 + 10 * (k + 1)} Y0 E{0.4 * 0.985:.5f}\n" for k in range(20))
    out = _lines(src)
    assert any(l.startswith("M67") and _q(l) == pytest.approx(0.0394) for l in out)
    slicer = sum(float(l.split("E")[1]) for l in src.splitlines() if " E" in l)
    assert _extruded(out) == pytest.approx(slicer, abs=0.006)


def test_merge_tolerance_zero_merges_nothing():
    src = "G90\nM83\nG1 X0 Y0\n" + "".join(f"G1 X{0.1 * (k + 1):.1f} Y0 E0.004\n" for k in range(20))
    assert convert(src, merge_tolerance=0).text.count("G1 X") == 21
    assert convert(src).text.count("G1 X") < 5


def test_ve_drift_compensates_instead_of_spamming_m67():
    # 50 short 1 mm moves with a 1 % downward drift: previously ve_drift stayed pinned
    # at +0.005 mm after move 12 and emitted M67 on almost every remaining move.
    src = "G90\nM83\nG1 X0 Y0\nG1 X1 Y0 E0.04\n" + "".join(
        f"G1 X{k + 2} Y0 E{0.04 * (0.99 if k % 2 == 0 else 0.995):.5f}\n" for k in range(50)
    )
    out = _lines(src)
    m67s = [l for l in out if l.startswith("M67") and _q(l) != 0.0]
    assert len(m67s) < 10
    slicer = sum(float(l.split("E")[1]) for l in src.splitlines() if " E" in l)
    assert _extruded(out) == pytest.approx(slicer, abs=0.006)
