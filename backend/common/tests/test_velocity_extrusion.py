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
    assert q(skip) == q(body)  # skipped or printed: LinuxCNC ends on the same ratio
