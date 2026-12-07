"""Klipper lines typed into an already converted ``.ngc`` (the editor).

The G-code converter runs on an upload; a ``.ngc`` saved from the editor
is written as it is. LinuxCNC refuses a raw ``BED_MESH_CALIBRATE
ADAPTIVE=1`` ("Bad character 'b' used") or ``LINE_PURGE`` in a program,
so saving a program passes it through :func:`fix_klipper_lines` first:

* ``Z_TILT_ADJUST`` / ``BED_MESH_CALIBRATE [ADAPTIVE=1]`` — commented out
  and added to the ``; LINUXCNC_UI_PRESTART:`` header line (run before
  the program, as on an upload);
* ``LINE_PURGE`` / ``ADAPTIVE_PURGE`` — the purge line
  (``core.gcode_purge``) from the file's ``; LINUXCNC_UI_BOUNDS:``.

Everything else is left as it is. A file with none of these comes back
unchanged (the same string).
"""
from __future__ import annotations

import re
from collections.abc import Sequence

from core.gcode_headers import (
    PRESTART_MARKER,
    PRESTART_STEPS,
    _commented,
    _split_comment,
    read_bounds,
    read_prestart,
)
from core.gcode_purge import PURGE_COMMAND, PurgePoint, purge_lines
from core.velocity_extrusion import VE_MARKER
from models.machineconfig.HardwareJsonModels import AdaptivePurge

_PROBE = re.compile(r"^\s*(Z_TILT_ADJUST|BED_MESH_CALIBRATE)\b", re.IGNORECASE)
_ADAPTIVE = re.compile(r"\bADAPTIVE\s*=\s*(\S+)", re.IGNORECASE)
_A_WORD = re.compile(r"\bA\s*([-+]?(?:\d+\.?\d*|\.\d+))", re.IGNORECASE)
_F_WORD = re.compile(r"\bF\s*([-+]?(?:\d+\.?\d*|\.\d+))", re.IGNORECASE)
_Q_RATIO = re.compile(r"^\s*M0*67\s+E0*0?\s+Q\s*([-+]?(?:\d+\.?\d*|\.\d+))", re.IGNORECASE)
_G = re.compile(r"\bG\s*0*(\d+(?:\.\d+)?)(?![0-9])", re.IGNORECASE)
#: the header lines sit in the file's first few lines
HEAD_LINES = 8


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def fix_klipper_lines(text: str, purge: AdaptivePurge | None = None,
                      bed: tuple[float, float, float, float] | None = None) -> tuple[str, list[str]]:
    """``(text, notes)``: ``text`` with its Klipper lines made runnable
    (see the module docstring)."""
    lines = text.split("\n")
    if not any(_PROBE.match(line) or PURGE_COMMAND.match(line) for line in lines):
        return text, []
    head = "\n".join(lines[:HEAD_LINES])
    bounds = read_bounds(head)
    ve = any(line.strip() == VE_MARKER for line in lines[:HEAD_LINES])
    steps = read_prestart(head)
    notes: list[str] = []
    relative, a_total, feed, ve_q, motion = False, 0.0, None, 0.0, 1
    out: list[str] = []
    for line in lines:
        code, comment = _split_comment(line)
        stripped = code.strip()
        probe = _PROBE.match(stripped)
        if probe:
            keyword = probe.group(1).upper()
            if keyword == "Z_TILT_ADJUST":
                step, what = "tilt", "Z_TILT_ADJUST"
            else:
                adaptive = _ADAPTIVE.search(stripped)
                if adaptive is not None and adaptive.group(1).lower() not in ("0", "false"):
                    step, what = "adaptive_mesh", "the bed mesh over the print's area"
                else:
                    step, what = "mesh", "the bed mesh"
            if step not in steps:
                steps.append(step)
            out.append(_commented(stripped, f"runs before the program: {what}", comment))
            continue
        if PURGE_COMMAND.match(stripped):
            point = PurgePoint(source=stripped, a_total=a_total, xyz_relative=relative, ve=ve, ve_q=ve_q,
                               feed=feed, motion=motion)
            block, note = purge_lines(point, purge or AdaptivePurge(), bounds, bed)
            out.append(block)
            if note:
                notes.append(note)
            continue
        out.append(line)
        # what the purge line needs to know of the lines before it
        for number in _G.findall(stripped):
            g = float(number)
            if g == 90:
                relative = False
            elif g == 91:
                relative = True
            elif g in (0, 1, 2, 3):
                motion = int(g)
        ratio = _Q_RATIO.match(stripped)
        if ratio:
            ve_q = float(ratio.group(1))
        a = _A_WORD.search(stripped)
        if a and not relative:  # G92 A<n> too: the count from there
            a_total = float(a.group(1))
        f = _F_WORD.search(stripped)
        if f:
            feed = float(f.group(1))
    return _with_prestart("\n".join(out), steps), notes


# @intent:INT-0025 Uploaded slicer G-code is converted line by line into LinuxCNC NGC
def _with_prestart(text: str, steps: Sequence[str]) -> str:
    """The ``; LINUXCNC_UI_PRESTART:`` line listing ``steps`` (in their run
    order), replacing the file's own or as its first line."""
    if not steps:
        return text
    header = f"{PRESTART_MARKER} {' '.join(s for s in PRESTART_STEPS if s in steps)}"
    lines = text.split("\n")
    for i, line in enumerate(lines[:HEAD_LINES]):
        if line.startswith(PRESTART_MARKER):
            lines[i] = header
            return "\n".join(lines)
    return header + "\n" + text


__all__ = ["fix_klipper_lines"]
