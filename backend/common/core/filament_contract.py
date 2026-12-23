"""The AMS M-codes and webgui pin names (no backend handshake — moves go
directly from NGC to ``io-<board>`` over ``core.motion_io``).

* ``M640 P<slot>`` (``ams_change.ngc``) — park, cut, unload, load, push, purge.
* ``M641`` (``ams_unload.ngc``) — unload the loaded slot.
* ``M642 P<slot>`` (``ams_load.ngc``) — feed slot to toolhead sensor, mark loaded, assist on.
* ``M643 P<slot>`` (``ams_feed.ngc``) — feed slot to toolhead sensor only.
* ``M644 P<0|1>`` (``ams_assist.ngc``) — feed assist for loaded slot on / off.

The NGC records the loaded slot with the user M-code ``M187 P<slot>``. A REMAP's
``P`` is ``#<p>`` in the remapped sub only: subs it calls get their arguments
as ``#1``, ``#2`` (``test_ams_ngc_calls.py`` checks every call).
"""
# @intent-file:INT-0029 The AMS tool change is an M640 NGC contract over HAL pins
from __future__ import annotations

PIN_CURRENT = "ams-current"
PIN_ABORT = "io-abort"

# Manual command port driven by webgui (works while paused)
PIN_MANUAL_START = "ams-manual-start"
PIN_MANUAL_MOTOR = "ams-manual-motor"
PIN_MANUAL_DISTANCE = "ams-manual-distance"
PIN_MANUAL_SPEED = "ams-manual-speed"
PIN_MANUAL_STOP = "ams-manual-stop"
PIN_MANUAL_DONE = "ams-manual-done"
PIN_MANUAL_ERROR = "ams-manual-error"
PIN_MANUAL_ON_SENSOR = "ams-manual-on-sensor"
PIN_MANUAL_MOVED = "ams-manual-moved"
PIN_MANUAL_ERROR_CODE = "ams-manual-error-code"

NO_SLOT = -1
UNKNOWN_SLOT = -2

M_CODE = "M640"
#: User M-code the NGC tells the backend the loaded slot with (``M187 P<slot>``).
RECORD_CODE = "M187"
REMAP = f"REMAP={M_CODE} modalgroup=10 argspec=P ngc=ams_change"

OP_CHANGE, OP_UNLOAD, OP_LOAD, OP_FEED, OP_ASSIST = 0, 1, 2, 3, 4
#: M-code -> (operation, NGC file, argspec)
OP_CODES = {
    "M641": (OP_UNLOAD, "ams_unload", ""),
    "M642": (OP_LOAD, "ams_load", "P"),
    "M643": (OP_FEED, "ams_feed", "P"),
    "M644": (OP_ASSIST, "ams_assist", "P"),
}
REMAPS = [REMAP, *(f"REMAP={code} modalgroup=10{f' argspec={spec}' if spec else ''} ngc={ngc}"
                   for code, (_, ngc, spec) in OP_CODES.items())]

__all__ = [
    "M_CODE",
    "NO_SLOT",
    "OP_ASSIST",
    "OP_CHANGE",
    "OP_CODES",
    "OP_FEED",
    "OP_LOAD",
    "OP_UNLOAD",
    "PIN_ABORT",
    "PIN_CURRENT",
    "PIN_MANUAL_DISTANCE",
    "PIN_MANUAL_DONE",
    "PIN_MANUAL_ERROR",
    "PIN_MANUAL_ERROR_CODE",
    "PIN_MANUAL_MOTOR",
    "PIN_MANUAL_MOVED",
    "PIN_MANUAL_ON_SENSOR",
    "PIN_MANUAL_SPEED",
    "PIN_MANUAL_START",
    "PIN_MANUAL_STOP",
    "RECORD_CODE",
    "REMAP",
    "REMAPS",
    "UNKNOWN_SLOT",
]
