"""Velocity extrusion: the contract between the converter, the HAL and the
Remora ``extruder`` component.

LinuxCNC's trajectory planner neither blends nor looks ahead across
segments that move an A / B / C axis (``tp.c``: "One of the segments has
rotary motion, aborting blend arc"; no tangent check either). With the
extruder as A every printing move ran as a string of small stops. Printing
moves are therefore pure X / Y / Z moves:

* the converter (``core.gcode_converter``) writes ``M67 E<VE_AOUT> Q<r>``
  — r = mm of filament per mm of path — when r changes, then the move
  without ``A``; ``Q0`` before a move that does not extrude and at the end.
  Extruder-only moves (retract, unretract, loading) keep ``A``.
* ``motion.analog-out-<VE_AOUT>`` (r), ``axis.x/y/z.pos-cmd`` and
  ``motion.motion-type`` reach the extruder component, which measures the
  tool's real speed from the position and adds r × speed × flow to the A
  joint, during feed / arc moves of a running program only
  (``ExtruderGuardHalMapper``). Not ``motion.current-vel``: in a parabolic
  corner blend LinuxCNC reports the sum of both segments' speeds there
  (over-extruded corners, seams and top layers).
* An abort resets r (``ON_ABORT_COMMAND`` -> ``on_abort.ngc``: ``M68 E<VE_AOUT> Q0``).
"""
# @intent-file:INT-0027 Printing moves carry velocity extrusion as a ratio, never an A axis move
from __future__ import annotations

#: motion.analog-out-NN for the extrusion ratio (the ACE uses 3).
VE_AOUT = 0
#: Header line of a file converted for velocity extrusion.
VE_MARKER = "; LINUXCNC_UI_VELOCITY_EXTRUSION"

__all__ = ["VE_AOUT", "VE_MARKER"]
