"""Velocity extrusion: the contract between the converter, the HAL and the
Remora ``extruder`` component."""
# @intent-file:INT-0027 Printing moves carry velocity extrusion as a ratio, never an A axis move
from __future__ import annotations

from core.motion_io import VE_RATIO as VE_AOUT

#: Header line of a file converted for velocity extrusion.
VE_MARKER = "; LINUXCNC_UI_VELOCITY_EXTRUSION"

__all__ = ["VE_AOUT", "VE_MARKER"]
