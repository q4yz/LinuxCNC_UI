"""Klipper lines typed into a converted .ngc (core.ngc_klipper) and the
editor's save (ProgramFileService.write_file)."""
from __future__ import annotations

from core.gcode_converter import convert, read_prestart
from core.ngc_klipper import fix_klipper_lines
from domain_file_services.ProgramFileService import ProgramFileService

BED = (0.0, 0.0, 250.0, 250.0)
PRINT = "G1 X100 Y100 F6000\nG1 X120 Y100 E5\nG1 X120 Y130 E10\n"


def _edited(*extra: str, **kw) -> str:
    """A converted file, then the user's lines typed in after its G28."""
    text = convert("G28\nM109 S220\n" + PRINT, **kw).text
    return text.replace("M109 P220\n", "M109 P220\n" + "".join(f"{line}\n" for line in extra), 1)


def test_probing_moves_into_the_header():
    fixed, notes = fix_klipper_lines(_edited("BED_MESH_CALIBRATE ADAPTIVE=1", "Z_TILT_ADJUST"))
    assert read_prestart(fixed) == ["home", "tilt", "adaptive_mesh"] and notes == []
    assert "; BED_MESH_CALIBRATE ADAPTIVE=1  ; [runs before the program: the bed mesh over the print's area]" in fixed
    assert "\nBED_MESH_CALIBRATE" not in fixed and "\nZ_TILT_ADJUST" not in fixed


def test_a_file_without_a_header_gets_one():
    fixed, _ = fix_klipper_lines("G0 X1\nBED_MESH_CALIBRATE\nM2\n")
    assert fixed.splitlines()[0] == "; LINUXCNC_UI_PRESTART: mesh"


def test_the_purge_line_from_the_bounds_header():
    fixed, notes = fix_klipper_lines(_edited("LINE_PURGE"), bed=BED)
    assert notes == [] and "\nLINE_PURGE" not in fixed
    lines = fixed.splitlines()
    i = lines.index(next(line for line in lines if "adaptive purge line" in line))
    assert lines[i + 1:i + 4] == ["G0 X95 Y90", "G0 Z0.8", "G1 X125 A30 F299.3"]
    assert lines[i + 5].startswith("G92 A0 ")
    assert read_prestart(fixed) == ["home"]  # unchanged


def test_velocity_extrusion_file():
    fixed, _ = fix_klipper_lines(_edited("LINE_PURGE", velocity_extrusion=True), bed=BED)
    assert "M67 E0 Q1  ; [velocity extrusion: purge line]" in fixed


def test_nothing_to_fix_is_unchanged():
    text = convert("G28\n" + PRINT).text
    assert fix_klipper_lines(text) == (text, [])


def test_the_editor_save_fixes_ngc_only(tmp_path, monkeypatch):
    service = ProgramFileService(str(tmp_path))
    monkeypatch.setattr(ProgramFileService, "_machine_payload", staticmethod(lambda: None))
    service.write_file("part.ngc", "G0 X1\nBED_MESH_CALIBRATE ADAPTIVE=1\nM2\n")
    assert (tmp_path / "part.ngc").read_text().startswith("; LINUXCNC_UI_PRESTART: adaptive_mesh\n")
    service.write_file("notes.txt", "BED_MESH_CALIBRATE\n")
    assert (tmp_path / "notes.txt").read_text() == "BED_MESH_CALIBRATE\n"
