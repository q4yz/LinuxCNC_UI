"""KAMP's LINE_PURGE (core.gcode_purge) and Klipper's Z_TILT_ADJUST /
BED_MESH_CALIBRATE [ADAPTIVE=1] in a slicer's start G-code."""
from __future__ import annotations

import re

import pytest
from core.gcode_converter import convert, read_prestart
from core.gcode_purge import FILAMENT_AREA
from domain_file_services.ProgramFileService import ProgramFileService
from models.machineconfig.HardwareJsonModels import AdaptivePurge

BED = (0.0, 0.0, 250.0, 250.0)
PRINT = "G1 X100 Y100 F6000\nG1 X120 Y100 E5\nG1 X120 Y130 E10\n"


def _out(text, **kw):
    return convert(text, **kw).text.splitlines()


def _block(out):
    start = next(i for i, line in enumerate(out) if "adaptive purge line" in line)
    end = next(i for i in range(start, len(out)) if out[i].startswith("G1 X100 Y100"))
    return out[start:end]


@pytest.mark.parametrize("command", ["LINE_PURGE", "ADAPTIVE_PURGE", "line_purge"])
def test_the_line_sits_in_front_of_the_print(command):
    out = _out(f"G28\n{command}\n" + PRINT, bed=BED)
    block = _block(out)
    # centred on the print (X 100..120), 10 mm in front of it (Y 100), 30 mm long
    assert block[1:3] == ["G0 X95 Y90", "G0 Z0.8"]
    feed = round(12.0 / FILAMENT_AREA * 60, 1)
    assert block[3] == f"G1 X125 A30 F{feed:g}"
    assert block[4].startswith("G1 A29.5 F2100") and block[5].startswith("G92 A0 ")
    assert block[6] == "G1 Z1.6 F600" and len(block) == 7  # no F to restore yet
    # the print's own A values go on unchanged; its area excludes the purge
    assert "G1 X120 Y100 A5" in out and "; LINUXCNC_UI_BOUNDS: 100 100 120 130" in out
    assert "G92 A0  ; [added: the extruder starts this print at A0 (A is written absolute)]" in out


def test_settings_and_the_bed_edges():
    purge = AdaptivePurge(purge_height=0.5, tip_distance=2, purge_margin=5, purge_amount=40, flow_rate=8)
    out = _out("LINE_PURGE\nG1 X2 Y3 F6000\nG1 X20 Y3 E5\n", purge=purge, bed=BED)
    block = out[out.index(next(line for line in out if "adaptive purge line" in line)):]
    # X clamped to the bed's 0 (40 mm still fit), Y clamped to 0
    assert block[1] == "G0 X0 Y0" and block[2] == "G0 Z0.5"
    assert block[3].startswith("G1 A2 ")  # the tip
    assert re.match(r"G1 X40 A42 F", block[4])


def test_little_room_shortens_the_line_and_extrudes_less():
    out = _out("LINE_PURGE\nG1 X240 Y100 F6000\nG1 X245 Y100 E5\n", bed=BED)
    line = next(line for line in out if line.startswith("G1 X250 A"))
    start = next(line for line in out if line.startswith("G0 X") and "Y90" in line)
    assert start == "G0 X227.5 Y90" and line.startswith("G1 X250 A22.5 ")


def test_velocity_extrusion_uses_the_ratio():
    out = _out("LINE_PURGE\n" + PRINT, velocity_extrusion=True, bed=BED)
    block = _block(out)
    assert block[3].startswith("M67 E0 Q1 ") and block[4].startswith("G1 X125 F")
    assert block[5].startswith("M67 E0 Q0 ") and block[6].startswith("G1 A-0.5 F2100")


def test_relative_moves_are_restored():
    out = _out("G91\nLINE_PURGE\nG1 X100 Y100 F6000\nG90\n" + PRINT, bed=BED)
    block = out[out.index(next(line for line in out if "adaptive purge line" in line)):]
    assert block[1].startswith("G90 ") and any(line.startswith("G91 ") for line in block[:12])


def test_no_print_area_or_a_macro():
    result = convert("LINE_PURGE\nG1 X1 Y1\n")
    assert "; LINE_PURGE  ; [no purge line: the file extrudes nowhere]" in result.text
    assert any("no print area" in note for note in result.notes)
    assert "o<line_purge> call" in convert("LINE_PURGE\n" + PRINT, macro_names=["line_purge"]).text


def test_klipper_probing_runs_before_the_program():
    out = _out("G28\nZ_TILT_ADJUST\nBED_MESH_CALIBRATE ADAPTIVE=1\n" + PRINT)
    assert out[0] == "; LINUXCNC_UI_PRESTART: home tilt adaptive_mesh"
    assert read_prestart("\n".join(out)) == ["home", "tilt", "adaptive_mesh"]
    assert "; BED_MESH_CALIBRATE ADAPTIVE=1  ; [runs before the program: the bed mesh over the print's area]" in out
    assert _out("BED_MESH_CALIBRATE ADAPTIVE=0\n" + PRINT)[0] == "; LINUXCNC_UI_PRESTART: mesh"
    assert _out("BED_MESH_CALIBRATE\n" + PRINT)[0] == "; LINUXCNC_UI_PRESTART: mesh"
    late = convert(PRINT + "Z_TILT_ADJUST\n")
    assert "; Z_TILT_ADJUST  ; [probing mid-program: not possible]" in late.text and late.notes


def test_the_bed_from_hardware_json():
    payload = {"axes": [{"id": "x", "position_min": -5, "position_max": 245}, {"id": "y", "position_max": 250},
                        {"id": "z", "position_max": 200}]}
    assert ProgramFileService._bed(payload) == (-5.0, 0.0, 245.0, 250.0)
    assert ProgramFileService._bed({"axes": [{"id": "x", "position_max": 200}]}) is None
    assert ProgramFileService._bed(None) is None
