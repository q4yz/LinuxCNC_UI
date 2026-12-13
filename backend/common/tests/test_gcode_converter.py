"""Marlin / slicer G-code -> LinuxCNC NGC (`core.gcode_converter`)."""
from __future__ import annotations

from models.machineconfig.HardwareJsonModels import FirmwareRetraction

import pytest

from core.gcode_converter import (
    A_CLEAR_LINE, A_ZERO_LINE, FILAMENT_MARKER, convert, needs_conversion, ngc_name, read_filament, read_prestart,
)


def _body(text):
    """The converted lines without the two A lines every extruding print
    starts with and the filament line (tested on their own)."""
    return [l for l in text.splitlines() if l not in (A_CLEAR_LINE, A_ZERO_LINE)
            and not l.startswith(FILAMENT_MARKER)]


def lines(text, macros=()):
    return _body(convert(text, macros).text)


def test_extrusion_becomes_absolute_a():
    out = lines("G90\nM82\nG92 E0\nG1 X10 E1.5 F1500\nG1 X20 E3\nG92 E0\nG1 E-0.8\nM83\nG1 X30 E0.5\nG1 E-0.4\n")
    moves = [l for l in out if l.startswith("G1")]
    assert moves == ["G1 X10 A1.5 F1500", "G1 X20 A3", "G1 A2.2", "G1 X30 A2.7", "G1 A2.3"]
    assert not any(l.startswith("G92") for l in out)  # no offset set by the moves


def test_relative_moves_write_the_delta():
    out = lines("G91\nG1 X1 E0.5\nG1 E0.25\nG90\nG1 X5 E2\n")
    assert [l for l in out if l.startswith("G1")] == ["G1 X1 A0.5", "G1 A0.25", "G1 X5 A2"]


def test_g92_keeps_xyz():
    assert "G92 Z0.2" in lines("G92 Z0.2 E0\n")


@pytest.mark.parametrize(
    ("marlin", "linuxcnc"),
    [
        ("M104 S215 T0", "M104 P215 Q0"),
        ("M109 R200", "M109 P200"),
        ("M140 S60", "M140 P60"),
        ("M190 S60", "M190 P60"),
        ("M106 S255", "M106 P255"),
        ("M106 S128 P1", "M106 P128 Q1"),
        ("M107", "M107"),
        ("M107 P1", "M107 Q1"),
        ("G4 S2", "G4 P2"),
        ("G4 P500", "G4 P0.5"),
        ("M117 Layer (1)", "(MSG, Layer [1])"),
    ],
)
def test_translated(marlin, linuxcnc):
    assert lines(marlin)[0] == linuxcnc


@pytest.mark.parametrize("code", ["M84", "M400", "M201 X1000", "M73 P10 R2", "T0"])
def test_commented_out(code):
    assert lines(code)[0].startswith(f"; {code}")


def test_start_gcode_g28_g29_run_before_the_program():
    out = lines("M190 S60\nG28\nG29\nG1 Z0.3\nG1 X0 Y20 E0.5\n")
    # the bed's M190 came first: it is hot before G29 probes it
    assert out[0] == "; LINUXCNC_UI_PRESTART: home level bed=60"
    assert read_prestart("\n".join(out)) == ["home", "level", "bed=60"]
    assert out[2].startswith("; G28") and "homing routine" in out[2]
    assert out[3].startswith("; G29") and "Z_TILT_ADJUST" in out[3]


def test_only_g28_lists_only_home():
    assert lines("G28 X Y\nG1 X1 Y1 E1\n")[0] == "; LINUXCNC_UI_PRESTART: home"
    assert read_prestart("G1 X1\n") == []


def test_g28_after_the_first_extrusion_parks():
    out = lines("G1 X1 Y1 E1\nG28 X\nG28 X0 Y0\nG28\nG29\n")
    assert out[1].startswith("o<g28> call [1] [0] [0]")
    assert out[2].startswith("o<g28> call [1] [1] [0]")
    assert out[3].startswith("o<g28> call [1] [1] [1]")
    assert out[4].startswith("; G29") and "not possible" in out[4]
    assert not out[0].startswith("; LINUXCNC_UI_PRESTART")


def test_z_only_extrusion_is_still_start_gcode():
    # A purge "G1 E5" without X/Y travel is not the print yet.
    assert lines("G1 E5\nG28\nG1 X1 Y1 E6\n")[0] == "; LINUXCNC_UI_PRESTART: home"


def test_linuxcnc_mcodes_pass():
    for code in ("M3 S1000", "M5", "M0", "M62 P0", "M150"):
        assert lines(code)[0] == code


def test_macro_calls():
    out = lines("start 60 215\nPRINT_START BED=60 EXTRUDER=215\nend\n", ["start", "print_start"])
    assert out[:2] == ["o<start> call [60] [215]", "o<print_start> call [60] [215]"]
    assert out[2].startswith("; end") and "no macro" in out[2]


def test_comments_and_thumbnails_pass_through():
    src = "; thumbnail begin 16x16 100\n; iVBORw0KGgo=\n; thumbnail end\nG1 X1 E1 ; first\n"
    out = lines(src)
    assert out[:3] == src.splitlines()[:3]
    assert out[3] == "G1 X1 A1  ; first"


def test_program_end():
    assert lines("G1 X1\n")[-1].startswith("M2")
    assert lines("G1 X1\nM30\n")[-1] == "M30"


def test_notes():
    notes = convert("G1 X1 Y1 E1\nG29\nM84\n").notes
    assert notes == ["line 2: 'G29' commented out", "line 3: M84 commented out"]


def test_names():
    assert ngc_name("part.gcode") == "part.ngc" and ngc_name("a/b.GCO") == "a/b.ngc"
    assert ngc_name("x.ngc") == "x.ngc"
    assert needs_conversion("part.gcode") and not needs_conversion("part.ngc")


def test_long_comment_line_is_cut_to_249_and_dots():
    from core.gcode_converter import MAX_LINE, convert

    line = "; " + "x" * 400
    out = convert(line + "\nM2\n").text.splitlines()
    assert out[0] == line[:249] + "..." and len(out[0]) == 252 == MAX_LINE
    exact = "; " + "y" * 250  # 252: kept as it is
    assert convert(exact + "\nM2\n").text.splitlines()[0] == exact
    one_over = "; " + "y" * 251  # 253: LinuxCNC already refuses it
    assert len(convert(one_over + "\nM2\n").text.splitlines()[0]) == 252


def test_converted_lines_fit_linuxcnc_line_buffer():
    # rs274ngc: fgets(line, LINELEN=255) fails when it reads 254 characters,
    # the "\n" included, so every line plus its newline must stay below 254
    from core.gcode_converter import convert

    text = "\n".join(["; " + "a" * 300, "G1 X1 ; " + "b" * 300, "G1 " + " ".join(f"X{k}" for k in range(80))])
    for line in convert(text + "\nM2\n").text.splitlines():
        assert len(line + "\n") < 254


def test_long_line_cut_inside_the_trailing_comment_keeps_the_code():
    from core.gcode_converter import convert

    out = convert("G1 X1 Y2 ; " + "c" * 300 + "\nM2\n").text.splitlines()[0]
    assert out.startswith("G1 X1 Y2 ;") and out.endswith("...") and len(out) == 252


def test_line_with_overlong_code_is_commented_out():
    from core.gcode_converter import convert

    result = convert("G1 " + " ".join(f"X{k}" for k in range(80)) + "\nM2\n")
    first = result.text.splitlines()[0]
    assert first.startswith("; G1 X0") and first.endswith("...") and len(first) <= 252
    assert any("longer than 252" in note for note in result.notes)


def test_fan_lines_for_missing_part_fans_are_commented_out():
    src = "M106 S255\nM106 P3 S255\nM107 P3\nM107\nM2\n"
    out = convert(src, part_fans=1)
    lines = out.text.splitlines()
    assert lines[0] == "M106 P255"
    assert lines[1].startswith("; M106 P3 S255") and "no part fan 3 on this machine" in lines[1]
    assert lines[2].startswith("; M107 P3")
    assert lines[3] == "M107"
    assert sum("commented out" in n for n in out.notes) == 2


def test_no_part_fan_comments_out_every_fan_line():
    lines = convert("M106 S128\nM107\nM2\n", part_fans=0).text.splitlines()
    assert all(l.startswith("; M10") and "this machine has no part fan" in l for l in lines[:2])


def test_unknown_fan_count_keeps_the_fan_lines():
    assert convert("M106 P3 S255\nM2\n").text.splitlines()[0] == "M106 P255 Q3"


def test_part_fan_count_matches_the_m182_helper():
    from domain_file_services.ProgramFileService import ProgramFileService

    payload = {
        "fans": [{"id": "fan", "pin": "PA8", "kind": "part"},
                 {"id": "hotend_fan", "pin": "PA9", "kind": "heater"},
                 {"id": "extruder_fan", "pin": "PA2", "kind": "part"}],
        "duplicate_pin_overrides": ["mcu:PA2"],  # the heater's placeholder fan
    }
    assert ProgramFileService._part_fans(payload) == 1
    assert ProgramFileService._part_fans({}) == 0
    assert ProgramFileService._part_fans(None) is None


def test_bare_m106_is_full_speed():
    assert convert("M106\nM2\n").text.splitlines()[0] == "M106 P255"


def test_convert_mdi_marlin_codes():
    from core.gcode_converter import convert_mdi

    assert convert_mdi("M104 S200 T1") == "M104 P200 Q1"
    assert convert_mdi("m109 s215") == "M109 P215"
    assert convert_mdi("M140 S60") == "M140 P60"
    assert convert_mdi("M190 S60 ; bed") == "M190 P60  ; bed"
    assert convert_mdi("M106 S128") == "M106 P128"
    assert convert_mdi("M106 P1 S255") == "M106 P255 Q1"
    assert convert_mdi("M107 P1") == "M107 Q1"  # Marlin: fan 1 off
    # already in LinuxCNC form, or not a Marlin code: unchanged
    for line in ("M106 P255", "M104 P200 Q0", "M106", "M107", "M107 Q1", "M1040 S2", "G1 X10 S3", "M3 S1000", "M104 S200 M8"):
        assert convert_mdi(line) == line


RETRACTION = FirmwareRetraction(retract_length=0.8, retract_speed=35, unretract_extra_length=0.1, unretract_speed=30)


def test_firmware_retraction_becomes_an_a_move_and_keeps_the_feed():
    lines = _body(convert("M83\nG1 X1 E2 F1500\nG10\nG10\nG1 X5\nG11\nG1 X6 E1\nM2\n", retraction=RETRACTION).text)
    assert lines[2] == "G1 A1.2 F2100  ; [G10: firmware retraction]"
    assert lines[3] == "F1500  ; [the file's feed rate again]"
    assert lines[4].startswith("; G10") and "already retracted" in lines[4]
    assert lines[6] == "G1 A2.1 F1800  ; [G11: firmware retraction]"
    assert lines[8] == "G1 X6 A3.1"  # A continues after the retraction's extra length


def test_firmware_retraction_without_config_and_g10_offsets_untouched():
    out = convert("G10\nG10 L20 P1 X0\nM2\n")
    lines = out.text.splitlines()
    assert lines[0].startswith("; G10") and "no [firmware_retraction]" in lines[0]
    assert lines[1] == "G10 L20 P1 X0"
    assert any("firmware_retraction" in n for n in out.notes)


def test_flow_offset_and_filament_change():
    lines = convert("M221 S95\nM221\nSET_GCODE_OFFSET Z=0.1\nSET_GCODE_OFFSET Z_ADJUST=-0.02 MOVE=1\nM600 B3\nM2\n").text.splitlines()
    assert lines[0] == "G92.1  ; [added: clears an earlier print's A offset]"
    assert lines[1].startswith("G92 A0")
    lines = lines[1:]
    assert lines[1:4] == ["M184 P95", lines[2], "M185 P0.1 Q0"] and lines[2].startswith("; M221")
    assert lines[4] == "M185 P-0.02 Q1"
    assert lines[5] == "M600"
    from core.gcode_converter import convert_mdi
    assert convert_mdi("M221 S90") == "M184 P90"


def test_objects_are_wrapped_for_exclusion():
    from core.gcode_converter import read_objects
    src = ("M83\nG1 X0 F3000\n; printing object box.stl id:0 copy 0\nG1 X1 E1 F1200\nM106 S100\n"
           "; stop printing object box.stl id:0 copy 0\nM486 S1\nG1 X2 E1\nM486 S-1\n"
           "EXCLUDE_OBJECT_START NAME=cyl\nG1 X3 E1\n;LAYER_CHANGE\nG1 Z0.4\nM2\n")
    text = convert(src).text
    lines = text.splitlines()
    assert read_objects(text) == ["box.stl", "1", "cyl"]
    assert lines[0].startswith("G92.1")
    start = next(i for i, l in enumerate(lines)
                 if l.startswith("o<exclude_1> if [#<_hal[webgui.exclude-object-0]> GT 0]  ; [object 'box.stl' excluded"))
    skip = lines[start + 1:lines.index("o<exclude_1> else")]
    # no per-line comments: the if line explains the branch once (size)
    assert skip == ["M106 P100", "G92 A1", "G0 X1", "F1200"]
    assert lines.index("o<exclude_1> endif") > lines.index("G1 X1 A1 F1200")
    assert "; M486 S1" in lines and any(l.startswith("o<exclude_2> if [#<_hal[webgui.exclude-object-1]> GT 0]  ; [object '1' excluded")
                                     for l in lines)
    # an object block ends at a layer change even without an end marker
    assert lines.index("o<exclude_3> endif") < lines.index(";LAYER_CHANGE")
    assert not any("exclude" in l for l in lines[lines.index(";LAYER_CHANGE"):])


def test_object_without_moves_is_not_wrapped_and_plain_files_unchanged():
    assert "o<exclude" not in convert("; OBJECT_ID: 5\nM106 S10\nM2\n").text
    plain = convert("G1 X1 E1\nM2\n").text.splitlines()
    assert plain[:4] == [
        "G92.1  ; [added: clears an earlier print's A offset]",
        "G92 A0  ; [added: the extruder starts this print at A0 (A is written absolute)]",
        f"{FILAMENT_MARKER} 1.0",
        "G1 X1 A1",
    ]  # no header; A starts at 0
    assert convert("G1 X1\nM2\n").text.splitlines()[0] == "G1 X1"  # no A: nothing added


def test_too_many_objects():
    from core.gcode_converter import MAX_OBJECTS, read_objects
    src = "".join(f"M486 S{k}\nG1 X{k} E1\n" for k in range(MAX_OBJECTS + 2)) + "M2\n"
    out = convert(src)
    assert len(read_objects(out.text)) == MAX_OBJECTS
    assert any("cannot be excluded" in n for n in out.notes)


def test_cura_mesh_comments_are_objects():
    from core.gcode_converter import read_objects
    src = ";LAYER:0\n;MESH:Body1.stl\nG1 X1 E1\n;MESH:NONMESH\nG0 X5\n;MESH:Body2.stl\nG1 X2 E1\n;LAYER:1\nM2\n"
    text = convert(src).text
    lines = text.splitlines()
    assert read_objects(text) == ["Body1.stl", "Body2.stl"]
    assert lines.index("o<exclude_1> endif") < lines.index(";MESH:NONMESH")
    assert lines.index("o<exclude_2> endif") < lines.index(";LAYER:1")
    assert "G0 X5" in lines[lines.index(";MESH:NONMESH"):lines.index(";MESH:Body2.stl")]


def test_pressure_advance_conversion():
    from core.gcode_converter import convert_mdi
    lines = convert("M900 K0.05\nM900\nSET_PRESSURE_ADVANCE ADVANCE=0.04 SMOOTH_TIME=0.04\nM2\n").text.splitlines()
    assert lines[0] == "M186 P0.05" and lines[1].startswith("; M900") and lines[2] == "M186 P0.04"
    assert convert_mdi("M900 K0.03") == "M186 P0.03"


def test_tool_changes_become_m640_with_a_filament_unit():
    text = "G1 X1 E1\nT1 ; color 2\nG1 X2 E1\nACE_CHANGE_TOOL TOOL=3\nT7\nT0\n"
    result = convert(text, tool_slots=4)
    lines = result.text.splitlines()
    assert "M640 P1  ; color 2" in lines and "M640 P3" in lines and "M640 P0" in lines
    assert any(line.startswith("; T7") and "no slot 7" in line for line in lines)
    assert lines[0].startswith("G92.1")  # M640 sets A with G92: an earlier print's offset is cleared
    # without a filament unit a T<n> stays commented out
    plain = convert(text).text.splitlines()
    assert not any(line.startswith("M640") for line in plain)
    assert any(line.startswith("; T1") for line in plain)


def test_a_second_print_starts_at_a0_after_the_header():
    """A is absolute from 0: without G92 A0 a second print wound the first
    print's filament back (A from ~3850 to 15)."""
    lines = convert("G28\nM83\nG1 X1 E15 F1500\nG1 X2 E15\nM2\n").text.splitlines()
    assert lines[0].startswith("; LINUXCNC_UI_PRESTART:")
    assert lines[1].startswith("G92.1") and lines[2].startswith("G92 A0")
    assert "G1 X1 A15 F1500" in lines and "G1 X2 A30" in lines


def test_the_filament_of_the_printing_moves_is_in_the_head():
    """The print statistics read it (``read_filament``): the printing moves'
    extrusion, retractions and their unretractions not counted."""
    src = "G90\nM83\nG1 X0 Y0\nG1 X10 Y0 E0.4\nG1 E-0.8\nG1 E0.8\nG1 X20 Y0 E0.5\n"
    for ve in (False, True):
        assert read_filament(convert(src, velocity_extrusion=ve).text) == pytest.approx(0.9)
    assert read_filament(convert("G1 X1\nM2\n").text) is None  # no extrusion: no line


def test_an_excluded_objects_skip_branch_has_no_moves_with_velocity_extrusion():
    """A move behind its M67 is one entry ("M67 ...\\nG3 ..."): the skip branch
    kept it, the excluded object was printed anyway, and its arcs started from
    the wrong point (LinuxCNC refused them: 539 in a Benchy)."""
    src = ("G90\nM83\nG1 X0 Y0\nEXCLUDE_OBJECT_DEFINE NAME=box\nEXCLUDE_OBJECT_START NAME=box\n"
           "G1 X10 Y0 E0.5 F1500\nG3 X10 Y10 I0 J5 E0.8\nX20 Y10 E0.4\nM106 S100\n"
           "EXCLUDE_OBJECT_END NAME=box\nG1 X30 Y30 F6000\n")
    lines = convert(src, velocity_extrusion=True, merge_moves=False).text.splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith("o<exclude_1> if"))
    skip = lines[start + 1:lines.index("o<exclude_1> else")]
    body = lines[lines.index("o<exclude_1> else") + 1:lines.index("o<exclude_1> endif")]
    codes = [l.split(";")[0].strip() for l in skip]
    # no printing move: one travel to where the object ended, extruding nothing
    moves = [c for c in codes if c.startswith(("G0", "G1", "G2", "G3", "X", "Y"))]
    assert moves == ["G0 X20 Y10"], skip
    assert codes[codes.index("G0 X20 Y10") - 1] == "M67 E0 Q0"
    assert any(c.startswith("M67") for c in codes) and "M106 P100" in codes
    assert any(l.startswith("G3 X10 Y10") for l in body) and any(l.startswith("X20 Y10") for l in body)


def test_an_object_whose_moves_all_follow_an_m67_is_still_wrapped():
    src = ("G90\nM83\nG1 X0 Y0\nEXCLUDE_OBJECT_START NAME=box\nG1 X10 Y0 E0.5 F1500\n"
           "EXCLUDE_OBJECT_END NAME=box\n")
    assert "o<exclude_1> if" in convert(src, velocity_extrusion=True, merge_moves=False).text


@pytest.mark.parametrize("command", ["TIMELAPSE_TAKE_FRAME", "M240", "M971 S11 C10 O0"])
def test_a_slicer_timelapse_frame_becomes_a_marked_dwell(command):
    from core.gcode_converter import TIMELAPSE_MARKER

    lines = convert(f"G90\nG1 X1 Y1\n{command}\nG1 X2 Y2\n").text.splitlines()
    dwell = next(l for l in lines if TIMELAPSE_MARKER in l)
    assert dwell.startswith("G4 P1  ") and command in dwell


def test_other_m971_and_a_timelapse_macro_are_left_alone():
    assert "[timelapse frame]" not in convert("M971 S5\n").text
    out = convert("TIMELAPSE_TAKE_FRAME\n", macro_names=["timelapse_take_frame"]).text
    assert "o<timelapse_take_frame> call" in out


def test_an_arc_after_an_excluded_object_starts_where_the_object_ended():
    """An Orca wipe arc right after EXCLUDE_OBJECT_END: with the object
    skipped, the nozzle stood where the object started and LinuxCNC refused
    the arc ("radius differs": 0.99 at the start, 36 at the end)."""
    src = ("G90\nM83\nG1 X0 Y0 Z0.2\nEXCLUDE_OBJECT_START NAME=box\nG1 X10 Y0 E0.5 F1500\n"
           "G1 X10 Y10 E0.5\nEXCLUDE_OBJECT_END NAME=box\nG2 X11 Y11 I1 J0 F9000\n")
    for ve in (False, True):
        lines = convert(src, velocity_extrusion=ve, merge_moves=False).text.splitlines()
        skip = lines[next(i for i, l in enumerate(lines) if l.startswith("o<exclude_1> if")) + 1:
                     lines.index("o<exclude_1> else")]
        assert "G0 X10 Y10 Z0.2" in skip
