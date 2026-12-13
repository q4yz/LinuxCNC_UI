"""Marlin / slicer G-code -> LinuxCNC NGC (`.agent/component/gcode_upload.md`).

A slicer writes G-code for Marlin/Klipper; LinuxCNC rejects much of it
(no ``E`` axis, unknown M-codes, ``G28`` meaning "go to stored
position"). Every uploaded ``.gcode`` file is converted line by line:

* ``E`` -> ``A`` (the extruder axis), always as an **absolute** A: the
  converter tracks ``M82`` / ``M83`` / ``G90`` / ``G91`` / ``G92 E`` and
  writes the running total, so no ``G92`` offset is ever set. Under
  ``G91`` the A delta is written, like X/Y/Z.
* ``M104 / M109 / M140 / M190 / M106 / M107`` keep their number (user
  M-code programs in ``machine_config/m_codes/``: LinuxCNC cannot REMAP
  M100-M199, ``marlin_mcodes``), Marlin's
  ``S`` / ``R`` (value) and ``T`` / ``P`` (heater / fan index) become
  ``P`` and ``Q``: ``M104 S200 T1`` -> ``M104 P200 Q1``. A bare ``M106``
  (full speed) is written ``M106 P255``. An ``M106`` / ``M107`` for a
  part fan the machine does not have (``part_fans``; the program would
  fail there: "this machine has no part fan") is commented out.
  :func:`convert_mdi` does the same for a line typed in MDI.
* ``G4 S2`` -> ``G4 P2``; ``G4 P500`` (Marlin: ms) -> ``G4 P0.5``.
* ``M117 text`` -> ``(MSG, text)``.
* ``G28`` / ``G29`` in the start G-code (before the first extruding
  move) cannot run inside a LinuxCNC program (homing needs MANUAL mode,
  probing MDI): they are commented out and listed in a header line,
  ``; LINUXCNC_UI_PRESTART: home level``, which the machine backend runs
  when the program is started — the machine's homing routine
  (``[homing_override]``), then ``Z_TILT_ADJUST`` (``[z_tilt]``). A
  later ``G28 X`` (parking in the end G-code) becomes a move to the home
  position, ``o<g28> call [1] [0] [0]`` (``machine_config/m_codes/g28.ngc``,
  the positions from the INI's ``[UI_HOME]``); a later ``G29`` is
  commented out. Klipper's ``Z_TILT_ADJUST`` and
  ``BED_MESH_CALIBRATE [ADAPTIVE=1]`` in the start G-code are listed the
  same way (``tilt``, ``mesh`` / ``adaptive_mesh``: only the print's
  area, ``; LINUXCNC_UI_BOUNDS:``).
* KAMP's ``LINE_PURGE`` (or ``ADAPTIVE_PURGE``) becomes a purge line just
  in front of the print (``core.gcode_purge``, the machine's
  ``[adaptive_purge]``).
* Marlin's ``T<n>`` and every M-code LinuxCNC does not know are
  commented out with a note (LinuxCNC aborts the program on an unknown
  M-code).
* A line naming a macro — ``start 60 200``,
  ``PRINT_START BED=60 EXTRUDER=200`` — becomes
  ``o<start> call [60] [200]`` when ``macros/<name>.ngc`` exists
  (values in the order given); otherwise it is commented out.
* Klipper's ``SET_LED LED=sb RED=1 INDEX=2`` and Marlin's
  ``M150 R255 U0 B0 [W] [P<brightness>] [I<index>] [S<strip>]`` become
  ``M183 P<0xRRGGBB> Q<chain * 100 + LED>`` (``machine_config/m_codes/M183``;
  chain = the ``[neopixel]`` in declaration order, LED from 1, 0 = all)
  when the machine has LEDs; a ``SET_LED`` naming no LED is commented out.
* ``M2`` is appended when the file has no ``M2`` / ``M30``.
* Firmware retraction: a bare ``G10`` / ``G11`` (no ``L``: that is a
  LinuxCNC offset) becomes the ``[firmware_retraction]`` move on A
  (``retraction``); without one it is commented out.
* ``M221 S<%>`` (flow) -> ``M184 P<%>``; ``SET_GCODE_OFFSET Z=`` /
  ``Z_ADJUST=`` -> ``M185 P<mm> Q0`` / ``Q1`` (the live Z offset). Both
  are user M-codes (``machine_config/m_codes``).
* ``M900 K<k>`` / ``SET_PRESSURE_ADVANCE ADVANCE=<k>`` -> ``M186 P<k>``
  (pressure advance, a user M-code).
* ``M600`` (filament change) stays: the machine REMAPs it (``m600.ngc``).
* A filament unit (``tool_slots``, the ACE Pro's 4): the slicer's tool
  change ``T<n>`` (and the ACE drivers' ``ACE_CHANGE_TOOL TOOL=<n>``)
  becomes ``M640 P<n>`` — REMAPped to ``ace_change.ngc`` (LinuxCNC's own
  ``T0`` means "no tool"). Without one ``T<n>`` is commented out.
* Objects (Klipper's ``EXCLUDE_OBJECT_START NAME=`` / ``_END``, Marlin's
  ``M486 S<n>`` / ``S-1``, slicer comments ``; printing object`` /
  ``; stop printing object``, ``; OBJECT_ID:`` and Cura's ``;MESH:<name>`` /
  ``;MESH:NONMESH``): each object's part of
  a layer is wrapped in ``o<exclude_N> if [#<_hal[webgui.exclude-object-K]>
  GT 0]`` — an excluded object skips its moves (its other lines still
  run) and sets A to where the moves would have left it (``G92 A``). The
  objects are listed in a header line, ``; LINUXCNC_UI_OBJECTS: [...]``
  (``read_objects``); at most :data:`MAX_OBJECTS`. A file with objects or
  ``M600`` / ``M640`` starts with ``G92.1`` (an earlier print's A offset
  cleared).
* Every file that moves A starts with ``G92.1`` and ``G92 A0``: A is
  written absolute from 0, so the print starts at A0 wherever the last
  print or a jog left the extruder (without it, a second print wound the
  whole first print's filament back).
* A line longer than :data:`MAX_LINE` (252) characters is cut to its
  first 249 and ``...`` (LinuxCNC refuses longer lines). The cut always
  falls in a comment; a line whose *code* is that long is commented out
  instead (a cut move would still run, wrong).

``;`` comments (and the slicer's thumbnail blocks) pass through:
LinuxCNC reads ``;`` as a comment.
"""
from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

from core.gcode_extrusion import (
    RATIO_DRIFT_MM,
    RATIO_HYSTERESIS,
    _E_WORD,
    _extrude,
    _path_length,
    _retraction,
    _ve_extrude,
    _ve_line,
    _ve_zero,
)
from core.gcode_purge import PURGE_COMMAND, PurgePoint, placeholder, placeholder_index, purge_lines
from core.gcode_headers import (
    BOUNDS_MARKER,
    FILAMENT_MARKER,
    MAX_OBJECTS,
    OBJECTS_MARKER,
    PRESTART_MARKER,
    PRESTART_BED,
    PRESTART_STEPS,
    _KLIPPER_NAME,
    _LAYER_BOUNDARY,
    _OBJECT_END_COMMENT,
    _OBJECT_START_COMMENTS,
    _WORD,
    _commented,
    _fmt,
    _grow_bounds,
    _object_marker,
    _split_comment,
    _words,
    read_bounds,
    read_filament,
    read_objects,
    read_prestart,
)
from core.led_color import encode, parse_set_led
from core.path_merge import MERGE_TOLERANCE_MM, MergeResult, iter_merged_lines, merge_short_moves
from core.velocity_extrusion import VE_AOUT, VE_MARKER
from models.machineconfig.HardwareJsonModels import AdaptivePurge, FirmwareRetraction

#: Marlin codes the machine INI remaps to its own subroutines.
REMAPPED_MCODES = frozenset({104, 109, 140, 190, 106, 107})
#: M-codes LinuxCNC knows itself (M100-M199 are user M-codes) and that
#: mean the same in a slicer's file. ``M70``-``M73`` are left out on
#: purpose: in LinuxCNC they save/restore modal state, in Marlin ``M73``
#: is the print progress — commented out like any unknown code.
_LINUXCNC_MCODES = frozenset(
    {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 19, 30, 48, 49, 50, 51, 52, 53, 60, 61, 62, 63, 64, 65, 66, 67, 68}
)

#: The longest line LinuxCNC takes; a longer one is cut to
#: :data:`CUT_AT` characters and ``...``. rs274ngc reads a line with
#: ``fgets(line, LINELEN, ...)`` (``LINELEN`` = 255) and raises "Command
#: too long" once it got 254 characters — and those include the ``\n``.
MAX_LINE = 252
CUT_AT = MAX_LINE - 3

_MACRO_LINE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)(?:\s+(.*))?$")
_NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)")


@dataclass
class ConversionResult:
    text: str
    #: One note per line that was changed in meaning or commented out.
    notes: list[str] = field(default_factory=list)


#: The two lines every extruding print starts with (after the header lines).
A_CLEAR_LINE = "G92.1  ; [added: clears an earlier print's A offset]"
A_ZERO_LINE = "G92 A0  ; [added: the extruder starts this print at A0 (A is written absolute)]"


@dataclass
class _State:
    xyz_relative: bool = False
    e_relative: bool = False
    e_position: float = 0.0  # E in the file's own coordinates
    a_total: float = 0.0     # the absolute A written so far
    has_end: bool = False
    printing: bool = False   # an extruding move was seen: start G-code is over
    bed: float = 0.0  # the start G-code's last M140 / M190 S (°C)
    prestart: list[str] = field(default_factory=list)
    leds: list[str] = field(default_factory=list)
    part_fans: int | None = None  # None: not known, every fan line kept
    retraction: FirmwareRetraction | None = None  # [firmware_retraction]
    retracted: bool = False
    feed: float | None = None  # the file's last F (restored after a retraction)
    uses_m600: bool = False  # M600 / M640: they set A with G92
    tool_slots: int | None = None  # a filament unit's slots: T<n> -> M640 P<n>
    objects: list[str] = field(default_factory=list)
    x: float | None = None  # the XY position (absolute moves)
    y: float | None = None
    z: float | None = None
    #: velocity extrusion (core.velocity_extrusion): printing moves without A
    ve: bool = False
    ve_q: float = 0.0  # the extrusion ratio LinuxCNC has now (M67 E0 Q)
    #: filament extruded beyond the slicer's (mm, + too much) by keeping a
    #: ratio within RATIO_HYSTERESIS instead of writing a new M67
    ve_drift: float = 0.0
    motion: int = 1    # the modal G0 / G1 / G2 / G3
    a_used: bool = False  # an A word was written
    bounds: list[float] | None = None  # xmin, ymin, xmax, ymax of the extruding moves
    filament: float = 0.0  # mm of filament the printing moves extrude
    purges: list[PurgePoint] = field(default_factory=list)  # LINE_PURGE: filled in at the end



# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def convert(
    text: str, macro_names: Iterable[str] = (), led_names: Sequence[str] = (), part_fans: int | None = None,
    retraction: FirmwareRetraction | None = None, tool_slots: int | None = None,
    velocity_extrusion: bool = False, merge_moves: bool = True,
    merge_tolerance: float = MERGE_TOLERANCE_MM,
    purge: AdaptivePurge | None = None, bed: tuple[float, float, float, float] | None = None,
) -> ConversionResult:
    """Convert a whole file (see the module docstring). ``led_names``:
    the machine's ``[neopixel]`` names, in declaration order;
    ``part_fans``: how many part fans ``M106`` / ``M107`` can reach
    (``None``: unknown, every fan line is kept); ``retraction``: the
    machine's ``[firmware_retraction]``; ``tool_slots``: a filament unit's
    slots (``T<n>`` -> ``M640 P<n>``), ``None`` without one;
    ``velocity_extrusion``: printing moves as X / Y / Z only, the extrusion
    per mm of path as ``M67 E0 Q`` (``core.velocity_extrusion``);
    ``merge_moves``: runs of short printing moves merged into longer lines
    within ``merge_tolerance`` mm (``core.path_merge``; 0: none);
    ``purge``: the machine's ``[adaptive_purge]`` (``None``: KAMP's
    defaults) and ``bed``: its X / Y travel (xmin, ymin, xmax, ymax) for
    ``LINE_PURGE`` (``core.gcode_purge``)."""
    macros = {name.lower() for name in macro_names}
    state = _State(leds=[name.lower() for name in led_names], part_fans=part_fans, retraction=retraction,
                   tool_slots=tool_slots, ve=velocity_extrusion)
    out: list[str] = []
    notes: list[str] = []
    block: dict[str, int] | None = None  # the open object block: start index in out, object index
    label = 0

    # @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
    def close_block() -> None:
        nonlocal block, label
        if block is None:
            return
        start, index = block["start"], block["index"]
        block = None
        body = out[start:]
        if not any(_is_move(part) for line in body for part in line.split("\n")):
            return
        label += 1
        name = f"o<exclude_{label}>"
        # An entry can be several lines (velocity extrusion: "M67 ...\nG1 ..."):
        # judged line by line, or a printing move behind its M67 stayed in the
        # skip branch — printed anyway, an arc from the wrong start point
        # (LinuxCNC refuses it). The M67 lines stay: no motion, and the ratio
        # after the branch is the one the code after it expects.
        # The ratio lines go too (only the last one matters; they were most
        # of the skip branch's size).
        skip = [part for line in body for part in line.split("\n")
                if not _is_move(part) and _split_comment(part)[0].strip() and not _is_ratio(part)]
        if not state.xyz_relative:
            skip.append(f"G92 A{_fmt(state.a_total)}")  # A as if it had been printed
            # Where the object's moves would have left the nozzle: the next
            # line may be an arc (an Orca wipe), whose I / J are relative to
            # it — from anywhere else LinuxCNC refuses it ("radius differs").
            end = " ".join(f"{axis}{_fmt(value)}" for axis, value in
                           (("X", state.x), ("Y", state.y), ("Z", state.z)) if value is not None)
            if end:
                if state.ve:
                    skip.append(_ve_line(0.0, None))  # no extrusion on the way
                skip.append(f"G0 {end}")
        if state.ve and state.ve_q != 0.0:
            skip.append(_ve_line(state.ve_q, None))  # the ratio after it
        if state.feed is not None:
            skip.append(f"F{_fmt(state.feed)}")  # its last feed rate
        out[start:] = [
            f"{name} if [#<_hal[webgui.exclude-object-{index}]> GT 0]  ; [object {state.objects[index]!r} excluded:"
            " its other lines, A and F as if printed, a travel to where it ended]",
            *skip,
            f"{name} else",
            *body,
            f"{name} endif",
        ]

    source = [raw.rstrip("\r") for raw in text.splitlines()]
    merge = (merge_short_moves(source, merge_tolerance) if merge_moves and merge_tolerance > 0
             else MergeResult(replace={}, drop=set()))
    if merge.merged:
        notes.append(f"{merge.merged} short printing moves merged into longer lines (within {merge_tolerance:g} mm)")
    for number, raw in enumerate(source, start=1):
        if number - 1 in merge.drop:
            continue
        raw = merge.replace.get(number - 1, raw)
        # split and parsed once per line; the helpers below share it
        code, comment = _split_comment(raw)
        marker, object_name = _object_marker(raw, code)
        if marker in ("start", "end", "boundary"):
            close_block()
        if marker == "start" and object_name is not None:
            if object_name not in state.objects:
                if len(state.objects) < MAX_OBJECTS:
                    state.objects.append(object_name)
                else:
                    notes.append(f"line {number}: more than {MAX_OBJECTS} objects: {object_name!r} cannot be excluded")
            if object_name in state.objects:
                block = {"start": len(out) + 1, "index": state.objects.index(object_name)}
        if marker in ("start", "end", "define"):
            out.append(f"; {raw.strip()}" if code.strip() else raw)
            continue
        words = _words(code)
        move = bool(words) and bool(_MOVE.match(code))
        _track_feed(words, move, state)
        line, note = _convert_line(raw, state, macros, (code, comment, words))
        # a modal move ("X20 Y10 E0.4", no G word) moves the nozzle as well
        _track_position(words, move or bool(words and _MODAL_MOVE.match(code)), state)
        line, cut_note = _limit_length(line)
        note = note or cut_note
        out.append(line)
        if note:
            notes.append(f"line {number}: {note}")
    close_block()
    if state.purges:
        # the print's area is known now: the purge lines in place
        for i, line in enumerate(out):
            index = placeholder_index(line)
            if index is None:
                continue
            out[i], note = purge_lines(state.purges[index], purge or AdaptivePurge(), state.bounds, bed)
            if note:
                notes.append(note)
            else:
                state.a_used = True
    if not state.has_end:
        if state.ve and state.ve_q != 0.0:
            out.append(_ve_line(0.0, "the end: no extrusion"))
        out.append("M2  ; [added: LinuxCNC needs a program end]")
    if state.ve:
        out.insert(0, f"M68 E{VE_AOUT} Q0  ; [velocity extrusion: the ratio starts at 0]")
        out.insert(0, VE_MARKER)
    # after the objects and bounds lines (read from the first few lines)
    if state.filament > 0:
        out.insert(0, f"{FILAMENT_MARKER} {state.filament:.1f}")
    if state.objects:
        out.insert(0, f"{OBJECTS_MARKER} {json.dumps(state.objects)}")
    if state.bounds is not None:
        out.insert(0, f"{BOUNDS_MARKER} " + " ".join(_fmt(v) for v in state.bounds))
    if state.objects or state.uses_m600 or state.a_total != 0 or state.a_used:
        # A is written absolute from 0: wherever the last print (or a jog)
        # left the extruder, this print starts at A0 — never winding back.
        out.insert(0, A_ZERO_LINE)
        out.insert(0, A_CLEAR_LINE)
    if state.prestart:
        steps = [s for s in PRESTART_STEPS if s in state.prestart]
        if state.bed > 0 and set(steps) & {"tilt", "level", "mesh", "adaptive_mesh"}:
            steps.append(f"{PRESTART_BED}{_fmt(state.bed)}")  # probe the hot bed
        out.insert(0, f"{PRESTART_MARKER} {' '.join(steps)}")
    return ConversionResult(text="\n".join(out) + "\n", notes=notes)


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _build_headers(state: _State) -> list[str]:
    """Header lines prepended to a converted program (same order as :func:`convert`)."""
    headers: list[str] = []
    if state.prestart:
        steps = [s for s in PRESTART_STEPS if s in state.prestart]
        if state.bed > 0 and set(steps) & {"tilt", "level", "mesh", "adaptive_mesh"}:
            steps.append(f"{PRESTART_BED}{_fmt(state.bed)}")  # probe the hot bed
        headers.append(f"{PRESTART_MARKER} {' '.join(steps)}")
    if state.objects or state.uses_m600 or state.a_total != 0 or state.a_used:
        headers.append(A_CLEAR_LINE)
        headers.append(A_ZERO_LINE)
    if state.bounds is not None:
        headers.append(f"{BOUNDS_MARKER} " + " ".join(_fmt(v) for v in state.bounds))
    if state.objects:
        headers.append(f"{OBJECTS_MARKER} {json.dumps(state.objects)}")
    if state.filament > 0:
        headers.append(f"{FILAMENT_MARKER} {state.filament:.1f}")
    if state.ve:
        headers.append(VE_MARKER)
        headers.append(f"M68 E{VE_AOUT} Q0  ; [velocity extrusion: the ratio starts at 0]")
    return headers


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _wrap_excluded_block(body: list[str], index: int, label: int, state: _State) -> list[str]:
    """Wrap one object's lines in ``o<exclude_N> if ... else ... endif``."""
    name = f"o<exclude_{label}>"
    skip = [part for line in body for part in line.split("\n")
            if not _is_move(part) and _split_comment(part)[0].strip() and not _is_ratio(part)]
    if not state.xyz_relative:
        skip.append(f"G92 A{_fmt(state.a_total)}")
        end = " ".join(f"{axis}{_fmt(value)}" for axis, value in
                       (("X", state.x), ("Y", state.y), ("Z", state.z)) if value is not None)
        if end:
            if state.ve:
                skip.append(_ve_line(0.0, None))
            skip.append(f"G0 {end}")
    if state.ve and state.ve_q != 0.0:
        skip.append(_ve_line(state.ve_q, None))
    if state.feed is not None:
        skip.append(f"F{_fmt(state.feed)}")
    return [
        f"{name} if [#<_hal[webgui.exclude-object-{index}]> GT 0]  ; [object {state.objects[index]!r} excluded:"
        " its other lines, A and F as if printed, a travel to where it ended]",
        *skip,
        f"{name} else",
        *body,
        f"{name} endif",
    ]


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def convert_file(
    source: Path, destination: Path, macro_names: Iterable[str] = (), led_names: Sequence[str] = (),
    part_fans: int | None = None, retraction: FirmwareRetraction | None = None, tool_slots: int | None = None,
    velocity_extrusion: bool = False, merge_moves: bool = True, merge_tolerance: float = MERGE_TOLERANCE_MM,
    purge: AdaptivePurge | None = None, bed: tuple[float, float, float, float] | None = None,
    max_notes: int = 50,
) -> tuple[list[str], int]:
    """Stream-convert ``source`` into ``destination`` without loading the
    whole program into memory. Returns ``(first max_notes notes, total note count)``.

    Produces the exact same output as :func:`convert`: pass 1 streams lines
    through :func:`core.path_merge.iter_merged_lines` into a sibling body
    file (buffering only the current exclude-object block); pass 2 prepends
    the few header lines and substitutes any ``LINE_PURGE`` placeholders.
    """
    macros = {name.lower() for name in macro_names}
    state = _State(leds=[name.lower() for name in led_names], part_fans=part_fans, retraction=retraction,
                   tool_slots=tool_slots, ve=velocity_extrusion)
    notes: list[str] = []
    note_count = 0
    block_index: int | None = None
    block_lines: list[str] = []
    label = 0
    body_path = destination.with_name(f".{destination.name}.body")

    # @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
    def add_note(text: str) -> None:
        nonlocal note_count
        note_count += 1
        if len(notes) < max_notes:
            notes.append(text)

    try:
        with source.open("r", encoding="utf-8", errors="replace") as src_fp, \
                body_path.open("w", encoding="utf-8", newline="\n") as body_fp:
            # @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
            def emit(line: str) -> None:
                if block_index is not None:
                    block_lines.append(line)
                else:
                    body_fp.write(line)
                    body_fp.write("\n")

            # @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
            def close_block() -> None:
                nonlocal block_index, block_lines, label
                if block_index is None:
                    return
                idx, body = block_index, block_lines
                block_index, block_lines = None, []
                if not any(_is_move(part) for line in body for part in line.split("\n")):
                    for line in body:
                        body_fp.write(line)
                        body_fp.write("\n")
                    return
                label += 1
                for line in _wrap_excluded_block(body, idx, label, state):
                    body_fp.write(line)
                    body_fp.write("\n")

            raw_lines = (line.rstrip("\r\n") for line in src_fp)
            merged_stats = [0]
            line_stream = (
                iter_merged_lines(raw_lines, merge_tolerance, merged_stats)
                if merge_moves and merge_tolerance > 0
                else enumerate(raw_lines, start=1)
            )
            for number, raw in line_stream:
                code, comment = _split_comment(raw)
                marker, object_name = _object_marker(raw, code)
                if marker in ("start", "end", "boundary"):
                    close_block()
                if marker == "start" and object_name is not None:
                    if object_name not in state.objects:
                        if len(state.objects) < MAX_OBJECTS:
                            state.objects.append(object_name)
                        else:
                            add_note(f"line {number}: more than {MAX_OBJECTS} objects: {object_name!r} cannot be excluded")
                    emit(f"; {raw.strip()}" if code.strip() else raw)
                    if object_name in state.objects:
                        block_index = state.objects.index(object_name)
                    continue
                if marker in ("start", "end", "define"):
                    emit(f"; {raw.strip()}" if code.strip() else raw)
                    continue
                words = _words(code)
                move = bool(words) and bool(_MOVE.match(code))
                _track_feed(words, move, state)
                line, note = _convert_line(raw, state, macros, (code, comment, words))
                _track_position(words, move or bool(words and _MODAL_MOVE.match(code)), state)
                line, cut_note = _limit_length(line)
                note = note or cut_note
                emit(line)
                if note:
                    add_note(f"line {number}: {note}")
            close_block()
            if not state.has_end:
                if state.ve and state.ve_q != 0.0:
                    emit(_ve_line(0.0, "the end: no extrusion"))
                emit("M2  ; [added: LinuxCNC needs a program end]")

        if merged_stats[0]:
            merge_note = f"{merged_stats[0]} short printing moves merged into longer lines (within {merge_tolerance:g} mm)"
            note_count += 1
            notes.insert(0, merge_note)
            if len(notes) > max_notes:
                notes.pop()

        resolved_purges: list[str] = []
        if state.purges:
            for point in state.purges:
                purge_text, p_note = purge_lines(point, purge or AdaptivePurge(), state.bounds, bed)
                resolved_purges.append(purge_text)
                if p_note:
                    add_note(p_note)
                else:
                    state.a_used = True

        headers = _build_headers(state)
        if not resolved_purges:
            with destination.open("wb") as dst_fp:
                if headers:
                    dst_fp.write(("\n".join(headers) + "\n").encode("utf-8"))
                with body_path.open("rb") as src_body:
                    shutil.copyfileobj(src_body, dst_fp, 64 * 1024)
        else:
            with destination.open("w", encoding="utf-8", newline="\n") as dst_fp:
                for header in headers:
                    dst_fp.write(header)
                    dst_fp.write("\n")
                with body_path.open("r", encoding="utf-8") as src_body:
                    for raw_line in src_body:
                        stripped = raw_line.rstrip("\n")
                        p_idx = placeholder_index(stripped)
                        if p_idx is not None:
                            dst_fp.write(resolved_purges[p_idx])
                            dst_fp.write("\n")
                        else:
                            dst_fp.write(raw_line)
    finally:
        body_path.unlink(missing_ok=True)
    return notes, note_count


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _limit_length(line: str) -> tuple[str, str | None]:
    """``line`` cut to :data:`MAX_LINE` (see the module docstring)."""
    if len(line) <= MAX_LINE:
        return line, None
    code, _comment = _split_comment(line)
    if len(code.rstrip()) <= CUT_AT:
        return line[:CUT_AT] + "...", None
    return "; " + line[:CUT_AT - 2] + "...", f"longer than {MAX_LINE} characters: commented out"


_MOVE = re.compile(r"^\s*(?:N\d+\s*)?G0*[0-3](?![0-9.])", re.IGNORECASE)
#: a modal move: axis / arc words without a G (the last G0-G3 still holds)
_RATIO = re.compile(rf"^\s*M67\s*E\s*{VE_AOUT}\b", re.IGNORECASE)
_MODAL_MOVE = re.compile(r"^\s*(?:N\d+\s*)?[XYZAIJKR]\s*[-+.\d]", re.IGNORECASE)


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _is_ratio(line: str) -> bool:
    """A velocity extrusion ratio line (``M67 E<VE_AOUT> Q...``)."""
    return _RATIO.match(_split_comment(line)[0]) is not None


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _is_move(line: str) -> bool:
    code = _split_comment(line)[0]
    return bool(_MOVE.match(code) or _MODAL_MOVE.match(code))


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _track_position(words: list[tuple[str, str]], move: bool, state: _State) -> None:
    """The XYZ position after an absolute G0-G3 (relative moves lose it)."""
    for letter, value in words:
        if letter == "G" and float(value) in (0, 1, 2, 3):
            state.motion = int(float(value))
    if not move:
        return
    values = dict(words)
    if state.xyz_relative:
        state.x = state.y = state.z = None
        return
    if "X" in values:
        state.x = float(values["X"])
    if "Y" in values:
        state.y = float(values["Y"])
    if "Z" in values:
        state.z = float(values["Z"])


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _track_feed(words: list[tuple[str, str]], move: bool, state: _State) -> None:
    """Remember the file's feed rate (a G0-G3 / bare F line's F)."""
    feed = None
    for letter, value in words:
        if letter == "M" or (letter == "G" and not move):
            return
        if letter == "F":
            feed = value
    if feed is not None:
        state.feed = float(feed)



# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _gcode_offset(stripped: str, comment: str) -> tuple[str, str | None]:
    """Klipper's ``SET_GCODE_OFFSET Z=`` / ``Z_ADJUST=`` -> ``M185``."""
    params = {k.upper(): v for k, v in re.findall(r"([A-Za-z_]+)\s*=\s*([-+]?(?:\d+\.?\d*|\.\d+))", stripped)}
    if "Z_ADJUST" in params:
        return f"M185 P{_fmt(float(params['Z_ADJUST']))} Q1" + (f"  {comment}" if comment else ""), None
    if "Z" in params:
        return f"M185 P{_fmt(float(params['Z']))} Q0" + (f"  {comment}" if comment else ""), None
    return _commented(stripped, "only Z / Z_ADJUST", comment), f"{stripped!r}: only Z / Z_ADJUST"



# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _convert_line(raw: str, state: _State, macros: set[str],
                  parsed: tuple[str, str, list[tuple[str, str]]] | None = None) -> tuple[str, str | None]:
    """``parsed``: (code, comment, words) when the caller split it already."""
    code, comment = (parsed[0], parsed[1]) if parsed is not None else _split_comment(raw)
    stripped = code.strip()
    if not stripped:
        return raw, None
    upper = stripped.upper()
    # A G-code word (G1 X…, the bulk of a print) is no keyword, macro or M117.
    if not (upper[0] == "G" and _WORD.match(stripped)):
        special = _special_line(stripped, upper, state, comment, macros)
        if special is not None:
            return special
    return _convert_words(raw, code, stripped, comment, state,
                          parsed[2] if parsed is not None else _words(stripped))


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _tool_change(stripped: str, tool: str | None, state: _State, comment: str) -> tuple[str, str | None]:
    """``T<n>`` -> ``M640 P<n>`` on a machine with a filament unit."""
    if not state.tool_slots:
        return _commented(stripped, "extruder select: one extruder", comment), None
    try:
        slot = int(float(tool or ""))
    except ValueError:
        return _commented(stripped, "tool change without a number", comment), None
    if not 0 <= slot < state.tool_slots:
        return _commented(stripped, f"no slot {slot}: the filament unit has {state.tool_slots}", comment), \
            f"T{slot} commented out (no such slot)"
    state.uses_m600 = True
    return _ve_zero(state) + f"M640 P{slot}" + (f"  {comment}" if comment else ""), None


#: A slicer's timelapse frame: Klipper's TIMELAPSE_TAKE_FRAME (OrcaSlicer /
#: PrusaSlicer timelapse G-code), Marlin's M240, Bambu's M971 S11.
TIMELAPSE_COMMAND = re.compile(r"^\s*(?:TIMELAPSE_TAKE_FRAME\b|M0*240(?![0-9.])|M0*971\s+S11\b)", re.IGNORECASE)
#: It becomes a dwell this long (s) marked with TIMELAPSE_MARKER: the
#: machine backend takes the frame while the head stands still.
TIMELAPSE_DWELL_S = 1.0
TIMELAPSE_MARKER = "[timelapse frame]"


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _special_line(stripped: str, upper: str, state: _State, comment: str,
                  macros: set[str]) -> tuple[str, str | None] | None:
    """Klipper keywords, a macro call, M117 — ``None`` for anything else."""
    if TIMELAPSE_COMMAND.match(stripped) and "timelapse_take_frame" not in macros:
        # The slicer's own timelapse frame (its layer change already moved
        # the head where it wants it): a dwell, so the head stands still
        # while the machine backend takes the frame (TimelapseService).
        return (_ve_zero(state) + f"G4 P{_fmt(TIMELAPSE_DWELL_S)}  ; {TIMELAPSE_MARKER} {stripped}"
                + (f"  {comment}" if comment else "")), None
    if PURGE_COMMAND.match(stripped) and upper.split()[0].lower() not in macros:
        # KAMP's purge line: written once the print's area is known (convert)
        state.purges.append(PurgePoint(source=stripped, a_total=state.a_total, xyz_relative=state.xyz_relative,
                                       ve=state.ve, ve_q=state.ve_q, feed=state.feed, motion=state.motion))
        return placeholder(len(state.purges) - 1), None
    keyword = upper.split()[0]
    if keyword in ("Z_TILT_ADJUST", "BED_MESH_CALIBRATE") and keyword.lower() not in macros:
        return _prestart_probe(stripped, keyword, state, comment)
    if upper.startswith("ACE_CHANGE_TOOL"):
        tool = re.search(r"TOOL\s*=\s*(-?\d+)", stripped, re.IGNORECASE)
        return _tool_change(stripped, tool.group(1) if tool else None, state, comment)
    if upper.startswith("SET_LED"):
        return _set_led(stripped, state, comment)
    if upper.startswith("SET_GCODE_OFFSET"):
        return _gcode_offset(stripped, comment)
    if upper.startswith("SET_PRESSURE_ADVANCE"):
        value = re.search(r"ADVANCE\s*=\s*([-+]?(?:\d+\.?\d*|\.\d+))", stripped, re.IGNORECASE)
        if value is None:
            return _commented(stripped, "only ADVANCE=", comment), None
        return f"M186 P{_fmt(float(value.group(1)))}" + (f"  {comment}" if comment else ""), None

    # A macro call: a word that is no G-code letter+number, then values.
    macro = _MACRO_LINE.match(stripped)
    if macro and not _WORD.match(stripped):
        name = macro.group(1).lower()
        args = _NUMBER.findall(macro.group(2) or "")
        if name in macros:
            call = f"o<{name}> call" + "".join(f" [{a}]" for a in args)
            return call + (f"  {comment}" if comment else ""), None
        return _commented(stripped, f"no macro '{name}'", comment), f"{stripped!r}: no macro {name}.ngc"

    if upper.startswith("M117"):
        message = stripped[4:].strip().replace("(", "[").replace(")", "]")
        return f"(MSG, {message})" + (f"  {comment}" if comment else ""), None
    return None


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _convert_words(raw: str, code: str, stripped: str, comment: str, state: _State,
                   words: list[tuple[str, str]]) -> tuple[str, str | None]:
    if not words:
        return raw, None
    letters = {letter for letter, _ in words}
    gcodes = [float(v) for letter, v in words if letter == "G"]
    mcodes = [float(v) for letter, v in words if letter == "M"]

    for g in gcodes:
        if g == 90:
            state.xyz_relative, state.e_relative = False, False
        elif g == 91:
            state.xyz_relative, state.e_relative = True, True
    for m in mcodes:
        if m in (2, 30):
            state.has_end = True

    if any(g in (28, 29) for g in gcodes):
        return _home_or_level(stripped, words, state, comment)
    if 92 in gcodes:
        return _g92(stripped, words, state, comment)
    if gcodes and gcodes[0] in (10, 11) and "L" not in letters:
        return _retraction(stripped, state, comment, unretract=gcodes[0] == 11)
    if 4 in gcodes:
        return _dwell(words, comment), None
    if "T" in letters and not mcodes and not gcodes:
        return _tool_change(stripped, dict(words).get("T"), state, comment)

    if mcodes:
        m = int(mcodes[0])
        if m in (140, 190) and not state.printing and "S" in letters:
            state.bed = max(0.0, float(dict(words)["S"]))
        if m == 82:
            state.e_relative = False
            return _commented(stripped, "absolute E: handled by the converter", comment), None
        if m == 83:
            state.e_relative = True
            return _commented(stripped, "relative E: handled by the converter", comment), None
        if m in (106, 107) and state.part_fans is not None:
            fan = _fan_index(words)
            if fan is None or fan >= state.part_fans:
                reason = ("this machine has no part fan" if state.part_fans == 0 or fan is None
                          else f"no part fan {fan} on this machine")
                return _commented(stripped, reason, comment), f"M{m} commented out: {reason}"
        if m in REMAPPED_MCODES:
            return _remapped(m, words, comment), None
        if m == 150 and state.leds:
            return _m150(words, comment), None
        if m == 221:
            percent = dict(words).get("S")
            if percent is None:
                return _commented(stripped, "M221 without S", comment), None
            return f"M184 P{percent}" + (f"  {comment}" if comment else ""), None
        if m == 900:  # Marlin linear advance K: pressure advance
            k = dict(words).get("K")
            if k is None:
                return _commented(stripped, "M900 without K", comment), None
            return f"M186 P{k}" + (f"  {comment}" if comment else ""), None
        if m == 600:
            state.uses_m600 = True
            return _ve_zero(state) + "M600" + (f"  {comment}" if comment else ""), None
        if m in (2, 30) and state.ve:
            return _ve_zero(state) + raw, None
        if m not in _LINUXCNC_MCODES and not 100 <= m <= 199:
            return _commented(stripped, "not a LinuxCNC M-code", comment), f"M{m} commented out"
        return raw, None

    if "E" in letters:
        return _extrude(code, words, state, comment), None
    if state.ve and letters & {"X", "Y", "Z"}:
        # a move that does not extrude (travel, Z hop): the ratio to 0 first
        return _ve_zero(state) + raw, None
    return raw, None


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _home_or_level(stripped: str, words: list[tuple[str, str]], state: _State, comment: str) -> tuple[str, str | None]:
    leveling = any(letter == "G" and float(v) == 29 for letter, v in words)
    if not state.printing:
        step = "level" if leveling else "home"
        if step not in state.prestart:
            state.prestart.append(step)
        what = "Z_TILT_ADJUST" if leveling else "the homing routine"
        return _commented(stripped, f"runs before the program: {what}", comment), None
    if leveling:
        return _commented(stripped, "leveling mid-program: not possible", comment), f"{stripped!r} commented out"
    # "G28 X" carries a bare letter (no number), so read the letters.
    axes = {c for c in stripped.upper() if c in "XYZ"} or {"X", "Y", "Z"}
    flags = " ".join(f"[{int(a in axes)}]" for a in "XYZ")
    return f"o<g28> call {flags}  ; {stripped} -> to the home position" + (f" {comment}" if comment else ""), None


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _prestart_probe(stripped: str, keyword: str, state: _State, comment: str) -> tuple[str, str | None]:
    """Klipper's ``Z_TILT_ADJUST`` / ``BED_MESH_CALIBRATE [ADAPTIVE=1]`` in
    the start G-code: run before the program, like ``G29``."""
    if state.printing:
        return _commented(stripped, "probing mid-program: not possible", comment), f"{stripped!r} commented out"
    if keyword == "Z_TILT_ADJUST":
        step, what = "tilt", "Z_TILT_ADJUST"
    else:
        adaptive = re.search(r"\bADAPTIVE\s*=\s*(\S+)", stripped, re.IGNORECASE)
        if adaptive is not None and adaptive.group(1).lower() not in ("0", "false"):
            step, what = "adaptive_mesh", "the bed mesh over the print's area"
        else:
            step, what = "mesh", "the bed mesh"
    if step not in state.prestart:
        state.prestart.append(step)
    return _commented(stripped, f"runs before the program: {what}", comment), None


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _led_call(color: int, chain: int, index: int, comment: str) -> str:
    return f"M183 P{color} Q{chain * 100 + index}" + (f"  {comment}" if comment else "")


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _set_led(stripped: str, state: _State, comment: str) -> tuple[str, str | None]:
    try:
        command = parse_set_led(stripped)
    except ValueError as exc:
        return _commented(stripped, str(exc), comment), f"{stripped!r}: {exc}"
    if command is None:
        return _commented(stripped, "not a command", comment), None
    if command.led not in state.leds:
        return _commented(stripped, f"no LED '{command.led}'", comment), f"{stripped!r}: no [neopixel {command.led}]"
    color = encode(command.red, command.green, command.blue, command.white)
    return _led_call(color, state.leds.index(command.led), command.index or 0, comment), None


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _m150(words: list[tuple[str, str]], comment: str) -> str:
    """Marlin ``M150 R U B W`` (0-255), ``P`` brightness, ``I`` LED (from
    0), ``S`` strip."""
    values = {letter: float(v) for letter, v in words if letter != "M"}
    scale = values.get("P", 255.0) / 255.0 / 255.0
    color = encode(values.get("R", 0) * scale, values.get("U", 0) * scale,
                   values.get("B", 0) * scale, values.get("W", 0) * scale)
    index = int(values["I"]) + 1 if "I" in values and values["I"] >= 0 else 0
    return _led_call(color, int(values.get("S", 0)), index, comment)


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _g92(stripped: str, words: list[tuple[str, str]], state: _State, comment: str) -> tuple[str, str | None]:
    values = dict(words)
    others = [f"{letter}{v}" for letter, v in words if letter in "XYZ"]
    if "E" in values:
        state.e_position = float(values["E"])
    if others:
        # A real G92 on X/Y/Z stays (rare in slicer output); E never does.
        return "G92 " + " ".join(others) + (f"  {comment}" if comment else ""), None
    return _commented(stripped, "E reset: handled by the converter", comment), None


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _dwell(words: list[tuple[str, str]], comment: str) -> str:
    values = dict(words)
    if "S" in values:
        seconds = float(values["S"])
    elif "P" in values:
        seconds = float(values["P"]) / 1000.0  # Marlin: P in ms
    else:
        seconds = 0.0
    return f"G4 P{_fmt(seconds)}" + (f"  {comment}" if comment else "")


_MARLIN_MDI = re.compile(r"^\s*M0*(104|106|107|109|140|190|221|900)(?![0-9.])", re.IGNORECASE)


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def convert_mdi(line: str) -> str:
    """A Marlin heater / fan code typed in MDI, ``M104 S200 T1``, as the
    user M-code takes it, ``M104 P200 Q1``; every other line, and one
    already in ``P`` / ``Q`` form (no ``S`` / ``R`` / ``T``), unchanged."""
    match = _MARLIN_MDI.match(line)
    if match is None:
        return line
    code, comment = _split_comment(line)
    words = _words(code)
    m = int(match.group(1))
    letters = [letter for letter, _ in words]
    if m == 900:  # Marlin linear advance: the pressure advance M-code
        k = dict(words).get("K")
        return line if k is None else f"M186 P{k}" + (f"  {comment}" if comment else "")
    # M107's only word is the fan: Marlin's P is the user M-code's Q.
    if not any(letter in "SRT" for letter in letters) and not (m == 107 and "P" in letters):
        return line
    if letters.count("M") != 1:
        return line  # another M-code on the line: leave it to LinuxCNC
    if m == 221:  # flow: the M184 user M-code
        percent = dict(words).get("S")
        return line if percent is None else f"M184 P{percent}" + (f"  {comment}" if comment else "")
    return _remapped(m, words, comment)


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _fan_index(words: list[tuple[str, str]]) -> int | None:
    """Marlin's fan index (``P``, default 0); ``None`` when it is not one."""
    raw = dict(words).get("P", "0")
    try:
        value = float(raw)
    except ValueError:
        return None
    return int(value) if value >= 0 and value == int(value) else None


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _remapped(m: int, words: list[tuple[str, str]], comment: str) -> str:
    """``M104 S200 T1`` -> ``M104 P200 Q1``; fans: ``M106 S255 P1`` -> ``M106 P255 Q1``."""
    values = dict(words)
    value = values.get("S") or values.get("R")
    if m in (106, 107):
        index = values.get("P")
    else:
        index = values.get("T")
        value = value if value is not None else values.get("P")
    parts = [f"M{m}"]
    if m == 106 and value is None:
        value = "255"  # Marlin: M106 without S is full speed
    if value is not None and m != 107:
        parts.append(f"P{value}")
    if index is not None:
        parts.append(f"Q{index}")
    return " ".join(parts) + (f"  {comment}" if comment else "")


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def ngc_name(filename: str) -> str:
    """``part.gcode`` -> ``part.ngc`` (other names unchanged)."""
    lower = filename.lower()
    for ext in (".gcode", ".gco", ".g"):
        if lower.endswith(ext):
            return filename[: -len(ext)] + ".ngc"
    return filename


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def needs_conversion(filename: str) -> bool:
    return ngc_name(filename) != filename


__all__ = [
    "A_CLEAR_LINE",
    "A_ZERO_LINE",
    "BOUNDS_MARKER",
    "ConversionResult",
    "FILAMENT_MARKER",
    "MAX_LINE",
    "MAX_OBJECTS",
    "OBJECTS_MARKER",
    "PRESTART_MARKER",
    "PRESTART_STEPS",
    "RATIO_DRIFT_MM",
    "RATIO_HYSTERESIS",
    "REMAPPED_MCODES",
    "convert",
    "convert_file",
    "convert_mdi",
    "needs_conversion",
    "ngc_name",
    "read_bounds",
    "read_filament",
    "read_objects",
    "read_prestart",
]
