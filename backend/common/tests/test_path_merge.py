"""Runs of short printing moves merged into longer lines (core.path_merge):
LinuxCNC 2.9 nearly stops between very short lines."""
from __future__ import annotations

import math

import pytest
from core.gcode_converter import convert
from core.path_merge import MERGE_TOLERANCE_MM, merge_short_moves


def _arc(radius: float, step_deg: float, count: int, e_per_mm: float, relative: bool = True) -> list[str]:
    """A curved wall: ``count`` short lines on a circle, like a slicer writes it."""
    lines = ["G90", "M83" if relative else "M82", f"G0 X{radius:.3f} Y0", "G92 E0"]
    e = 0.0
    x0, y0 = radius, 0.0
    for i in range(1, count + 1):
        a = math.radians(step_deg * i)
        x, y = radius * math.cos(a), radius * math.sin(a)
        de = round(math.hypot(x - x0, y - y0) * e_per_mm, 5)
        e += de
        lines.append(f"G1 X{x:.3f} Y{y:.3f} E{de if relative else round(e, 5):.5f}")
        x0, y0 = x, y
    return lines


def _apply(lines: list[str]) -> list[str]:
    merge = merge_short_moves(lines)
    return [merge.replace.get(i, line) for i, line in enumerate(lines) if i not in merge.drop]


def _is_print_move(line: str) -> bool:
    return line.startswith(("G1 ", "G2 ", "G3 "))


def _e_total(lines: list[str]) -> float:
    return sum(float(w[1:]) for line in lines for w in line.split() if _is_print_move(line) and w.startswith("E"))


def test_a_curved_wall_of_short_lines_becomes_fewer_longer_moves() -> None:
    src = _arc(radius=20.0, step_deg=0.6, count=60, e_per_mm=0.04)  # ~0.21 mm lines
    out = _apply(src)
    moves = [l for l in out if _is_print_move(l)]
    assert len(moves) == 1 and moves[0].startswith("G3 ")  # all 60 facets -> 1 smooth arc
    assert _e_total(moves) == pytest.approx(_e_total(src), abs=1e-4)  # no filament lost
    end = lambda line: [float(w[1:]) for w in line.split()[1:3]]
    assert end(moves[-1]) == end(src[-1])  # same end point


def test_every_slicer_point_stays_within_the_tolerance() -> None:
    src = _arc(radius=5.0, step_deg=2.0, count=40, e_per_mm=0.04)
    out = _apply(src)
    moves = [l for l in out if _is_print_move(l)]
    assert len(moves) == 1 and moves[0].startswith("G3 ")
    words = {w[0]: float(w[1:]) for w in moves[0].split()[1:]}
    cx, cy = 5.0 + words["I"], 0.0 + words["J"]
    r_start = math.hypot(words["I"], words["J"])
    r_end = math.hypot(words["X"] - cx, words["Y"] - cy)
    assert abs(r_start - r_end) < 1e-4  # LinuxCNC endpoint radius match
    for line in src[4:]:
        p = (float(line.split()[1][1:]), float(line.split()[2][1:]))
        assert abs(math.hypot(p[0] - cx, p[1] - cy) - r_start) <= MERGE_TOLERANCE_MM + 1e-9


def _dist(p, a, b) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy)))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def test_absolute_e_keeps_the_last_e() -> None:
    src = _arc(radius=20.0, step_deg=0.6, count=30, e_per_mm=0.04, relative=False)
    out = _apply(src)
    assert float(out[-1].split("E")[-1]) == pytest.approx(float(src[-1].split("E")[-1]))
    assert len([l for l in out if _is_print_move(l)]) < 10


def test_modal_g1_moves_are_merged_and_g1_restored_after_arc() -> None:
    # Modal G1 moves on a straight line merge into one G1
    straight = ["G90", "M83", "G0 X0 Y0", "G1 X1 Y0 E0.04", "X2 Y0 E0.04", "X3 Y0 E0.04"]
    assert _apply(straight)[-1] == "G1 X3 Y0 E0.12"
    # A modal move immediately after a fitted arc gets G1 restored explicitly
    arc_then_modal = _arc(radius=10.0, step_deg=3.0, count=10, e_per_mm=0.04) + ["X50 Y50 E1.0"]
    out = _apply(arc_then_modal)
    assert any(l.startswith("G3 ") for l in out)
    assert out[-1] == "G1 X50 Y50 E1.0"


@pytest.mark.parametrize("breaker", [
    ";TYPE:Outer wall", "G1 Z0.4", "G0 X2 Y0", "G1 E-0.8", "M106 S255", "G1 F1200",
])
def test_a_run_ends_at_anything_but_a_plain_printing_move(breaker: str) -> None:
    src = ["G90", "M83", "G0 X0 Y0", "G1 X1 Y0 E0.04", "G1 X2 Y0 E0.04", breaker,
           "G1 X3 Y0 E0.04", "G1 X4 Y0 E0.04"]
    out = _apply(src)
    assert breaker in out
    before, after = out[: out.index(breaker)], out[out.index(breaker) + 1:]
    assert [l for l in before if l.startswith("G1 X")] == ["G1 X2 Y0 E0.08"]
    assert [l for l in after if l.startswith("G1 X")][-1] == "G1 X4 Y0 E0.08"


def test_a_corner_a_new_width_or_a_turn_back_is_not_merged() -> None:
    corner = ["G90", "M83", "G0 X0 Y0", "G1 X1 Y0 E0.04", "G1 X1 Y1 E0.04"]
    assert _apply(corner) == corner
    width = ["G90", "M83", "G0 X0 Y0", "G1 X1 Y0 E0.04", "G1 X2 Y0 E0.06"]
    assert _apply(width) == width
    back = ["G90", "M83", "G0 X0 Y0", "G1 X2 Y0 E0.08", "G1 X1 Y0 E0.04"]
    assert _apply(back) == back


def test_a_feed_on_the_first_move_is_kept() -> None:
    src = ["G90", "M83", "G0 X0 Y0", "G1 X1 Y0 E0.04 F1800", "G1 X2 Y0 E0.04", "G1 X3 Y0 E0.04"]
    assert _apply(src)[-1] == "G1 X3 Y0 E0.12 F1800"


def test_relative_xyz_and_comments_on_moves_are_left_alone() -> None:
    rel = ["G91", "G1 X1 Y0 E0.04", "G1 X1 Y0 E0.04"]
    assert _apply(rel) == rel
    commented = ["G90", "M83", "G0 X0 Y0", "G1 X1 Y0 E0.04 ; a", "G1 X2 Y0 E0.04 ; b"]
    assert _apply(commented) == commented


def test_convert_merges_by_default_and_notes_it() -> None:
    src = "\n".join(_arc(radius=20.0, step_deg=0.6, count=60, e_per_mm=0.04)) + "\n"
    merged, plain = convert(src), convert(src, merge_moves=False)
    count = lambda r: sum(1 for l in r.text.splitlines() if l.startswith(("G1 X", "G2 X", "G3 X")))
    assert count(merged) < count(plain) / 3
    assert any("merged" in n for n in merged.notes)
    last_a = lambda r: [l for l in r.text.splitlines() if l.startswith(("G1 X", "G2 X", "G3 X"))][-1].split()[-1]
    assert last_a(merged) == last_a(plain)  # same filament at the end


@pytest.mark.parametrize("stored, expected", [
    (None, 0.02), (0.03, 0.03), (0, 0.0), (0.5, 0.05), (-1, 0.0), ("x", 0.02), (True, 0.02),
])
def test_the_merge_tolerance_setting_is_clamped(monkeypatch, stored, expected) -> None:
    import core.ui_settings_reader as reader
    from domain_file_services.ProgramFileService import ProgramFileService

    monkeypatch.setattr(reader, "read_ui_setting", lambda key, default=None, path=None: default if stored is None else stored)
    assert ProgramFileService._merge_tolerance() == pytest.approx(expected)
