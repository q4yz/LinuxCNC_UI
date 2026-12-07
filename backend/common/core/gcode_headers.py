"""Header markers, metadata readers, object markers, and tokenization helpers
for converted LinuxCNC NGC programs.

Layer 0 of the ``gcode_converter`` module DAG (stdlib only at runtime).
"""
from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.gcode_converter import _State

#: The header line listing the file's objects, index = HAL pin number.
OBJECTS_MARKER = "; LINUXCNC_UI_OBJECTS:"
#: The header line with the area the print extrudes in (adaptive bed mesh).
BOUNDS_MARKER = "; LINUXCNC_UI_BOUNDS:"
#: The print's filament (mm, the extruding moves' sum): ``; LINUXCNC_UI_FILAMENT_MM: 1234.5``
#: (the print statistics).
FILAMENT_MARKER = "; LINUXCNC_UI_FILAMENT_MM:"

#: Objects that can be excluded (``webgui.exclude-object-0`` ... ``-31``).
MAX_OBJECTS = 32

#: The header line listing what runs before the program (``read_prestart``).
PRESTART_MARKER = "; LINUXCNC_UI_PRESTART:"
#: Steps it may list, in the order they run: ``home`` (G28), ``tilt``
#: (Z_TILT_ADJUST), ``level`` (G29: Z_TILT_ADJUST then the mesh),
#: ``mesh`` / ``adaptive_mesh`` (BED_MESH_CALIBRATE [ADAPTIVE=1]).
PRESTART_STEPS = ("home", "tilt", "level", "mesh", "adaptive_mesh")
#: ``bed=<°C>``: the start G-code's bed temperature (M140 / M190 before
#: its probing), reached before the bed is probed — a mesh of the hot bed.
PRESTART_BED = "bed="
_BED_STEP = re.compile(r"^bed=\d+(?:\.\d+)?$")

_WORD = re.compile(r"([A-Za-z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")

_LAYER_BOUNDARY = re.compile(
    r"^\s*;\s*(?:LAYER_CHANGE|CHANGE_LAYER|LAYER:|MACHINE_END_GCODE_START|EXECUTABLE_BLOCK_END|END_PRINT|End of Gcode)",
    re.IGNORECASE,
)
_OBJECT_START_COMMENTS = (
    re.compile(r"^\s*;\s*printing object\s+(.+?)\s*$", re.IGNORECASE),
    re.compile(r"^\s*;\s*OBJECT_ID:\s*(\S+)", re.IGNORECASE),
    re.compile(r"^\s*;\s*MESH:(.+?)\s*$", re.IGNORECASE),  # Cura
)
_OBJECT_END_COMMENT = re.compile(r"^\s*;\s*(?:stop printing object|MESH:NONMESH\s*$)", re.IGNORECASE)
_KLIPPER_NAME = re.compile(r"NAME\s*=\s*(\S+)", re.IGNORECASE)


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _fmt(value: float) -> str:
    text = f"{value:.5f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _split_comment(line: str) -> tuple[str, str]:
    """``(code, comment)``; the comment keeps its leading ``;``."""
    index = line.find(";")
    if index < 0:
        return line, ""
    return line[:index], line[index:]


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _commented(code: str, reason: str, comment: str) -> str:
    return f"; {code.strip()}  ; [{reason}]{(' ' + comment) if comment else ''}"


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _words(code: str) -> list[tuple[str, str]]:
    # upper-cased once: the letters come out upper case, the numbers unchanged
    return _WORD.findall(code.upper())


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def read_objects(head: str) -> list[str]:
    """The objects of a converted file (its header line), index = the
    ``webgui.exclude-object-<index>`` pin; ``[]`` for any other file."""
    for line in head.splitlines()[:5]:
        if line.startswith(OBJECTS_MARKER):
            try:
                value = json.loads(line[len(OBJECTS_MARKER):])
            except ValueError:
                return []
            return [str(v) for v in value] if isinstance(value, list) else []
    return []


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _object_marker(raw: str, code: str | None = None) -> tuple[str | None, str | None]:
    """``("start", name)``, ``("end", None)``, ``("define", None)`` (an
    object marker line, not converted), ``("boundary", None)`` (a layer
    change / the end G-code: ends an object block, the line stays) or
    ``(None, None)``. ``code``: the line without its comment, if split."""
    code = (_split_comment(raw)[0] if code is None else code).strip()
    if code and code[0] in "Gg":
        return None, None  # a move: the common case, no marker
    upper = code.upper()
    if upper.startswith("EXCLUDE_OBJECT_START"):
        match = _KLIPPER_NAME.search(code)
        return ("start", match.group(1)) if match else ("define", None)
    if upper.startswith("EXCLUDE_OBJECT_END"):
        return "end", None
    if upper.startswith("EXCLUDE_OBJECT"):
        return "define", None  # EXCLUDE_OBJECT_DEFINE, EXCLUDE_OBJECT NAME= (runtime)
    m486 = re.match(r"^M0*486\b(.*)$", upper)
    if m486:
        value = dict(_words(code))
        if "S" in value:
            number = int(float(value["S"]))
            return ("end", None) if number < 0 else ("start", str(number))
        return "define", None  # M486 T<count>, A<name>
    if code:
        if upper.split()[0] in ("M2", "M02", "M30"):
            return "boundary", None
        return None, None
    if _OBJECT_END_COMMENT.match(raw):
        return "end", None
    for pattern in _OBJECT_START_COMMENTS:
        match = pattern.match(raw)
        if match:
            name = match.group(1).strip()
            name = re.sub(r"\s+id:\s*\d+.*$", "", name, flags=re.IGNORECASE).strip() or name
            return "start", name
    if _LAYER_BOUNDARY.match(raw):
        return "boundary", None
    return None, None


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def read_filament(head: str) -> float | None:
    """The print's filament in mm from the converted file's head
    (:data:`FILAMENT_MARKER`), ``None`` without one."""
    for line in head.splitlines():
        if line.startswith(FILAMENT_MARKER):
            try:
                return float(line[len(FILAMENT_MARKER):].strip())
            except ValueError:
                return None
    return None


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def read_bounds(head: str) -> tuple[float, float, float, float] | None:
    """The area a converted file extrudes in, ``(xmin, ymin, xmax, ymax)``;
    ``None`` for any other file."""
    for line in head.splitlines()[:6]:
        if line.startswith(BOUNDS_MARKER):
            try:
                x0, y0, x1, y1 = (float(v) for v in line[len(BOUNDS_MARKER):].split())
            except ValueError:
                return None
            return x0, y0, x1, y1
    return None


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _grow_bounds(state: _State, x: float, y: float) -> None:
    if state.bounds is None:
        state.bounds = [x, y, x, y]
    else:
        b = state.bounds
        b[0], b[1], b[2], b[3] = min(b[0], x), min(b[1], y), max(b[2], x), max(b[3], y)


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def read_prestart(head: str) -> list[str]:
    """The steps a converted file asks to run before it starts (its
    first lines), ``[]`` for any other file."""
    for line in head.splitlines()[:5]:
        if line.startswith(PRESTART_MARKER):
            return [s for s in line[len(PRESTART_MARKER):].split() if s in PRESTART_STEPS or _BED_STEP.match(s)]
    return []


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def prestart_bed(steps: list[str]) -> float | None:
    """The bed temperature ``steps`` heat to before probing, or ``None``."""
    for step in steps:
        if _BED_STEP.match(step):
            return float(step[len(PRESTART_BED):])
    return None


__all__ = [
    "BOUNDS_MARKER",
    "FILAMENT_MARKER",
    "MAX_OBJECTS",
    "OBJECTS_MARKER",
    "PRESTART_MARKER",
    "PRESTART_BED",
    "PRESTART_STEPS",
    "prestart_bed",
    "read_bounds",
    "read_filament",
    "read_objects",
    "read_prestart",
]
