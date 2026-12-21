"""The AMS tool change's contract between the NGC, HAL and the backend.

``M640 P<slot>`` (``machine_config/m_codes/ams_change.ngc``) parks, cuts
and then asks the machine backend (``services.filament.AmsService``) for
the filament change over HAL — LinuxCNC's motion I/O, netted to the
``webgui`` component in ``webgui_connections.hal``:

    M68 E<SLOT_AOUT> Q<slot>   motion.analog-out-NN  -> webgui.ams-slot     (-1: unload only)
    M64 P<REQUEST_DOUT>        motion.digital-out-NN -> webgui.ams-request  (rising edge: go)
    M66 P<DONE_DIN> L3         webgui.ams-done       -> motion.digital-in-NN
                               webgui.ams-error      -> motion.digital-in-NN (with done: it failed)
    M65 P<REQUEST_DOUT>        request low: the backend clears done / error

The explicit M-codes (``ams_ops.ngc``, one shared hand-over) send an
operation on ``OP_AOUT`` -> ``webgui.ams-op`` with the same request:

    0  change to the slot (M640, the whole tool change)
    1  unload the loaded slot (M641)
    2  load slot P (M642: to the toolhead sensor, then feed assist / buffer)
    3  feed slot P to the toolhead sensor only (M643)
    4  feed assist / buffer for the loaded slot on (P1) or off (P0) (M644)

``webgui.ams-enable`` is ``halui.machine.is-on`` (out of E-stop and the
machine on): while it is FALSE the backend halts the unit, aborts a change
and refuses every move.

``webgui.ams-current`` is the loaded slot (-1 none, -2 unknown) for the
NGC's "already loaded" check.
"""
# @intent-file:INT-0029 The AMS tool change is an M640 NGC contract over HAL pins
from __future__ import annotations

REQUEST_DOUT = 3
SLOT_AOUT = 3
OP_AOUT = 2
DONE_DIN = 3
ERROR_DIN = 2

PIN_REQUEST = "ams-request"
PIN_SLOT = "ams-slot"
PIN_DONE = "ams-done"
PIN_ERROR = "ams-error"
PIN_CURRENT = "ams-current"
PIN_ENABLE = "ams-enable"
PIN_OP = "ams-op"
ENABLE_SOURCE = "halui.machine.is-on"

NO_SLOT = -1
UNKNOWN_SLOT = -2

M_CODE = "M640"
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
    "DONE_DIN", "ENABLE_SOURCE", "ERROR_DIN", "OP_AOUT", "OP_ASSIST", "OP_CHANGE", "OP_CODES",
    "OP_FEED", "OP_LOAD", "OP_UNLOAD", "PIN_OP", "REMAPS", "M_CODE", "NO_SLOT", "PIN_CURRENT",
    "PIN_DONE", "PIN_ENABLE", "PIN_ERROR", "PIN_REQUEST", "PIN_SLOT",
    "REMAP", "REQUEST_DOUT", "SLOT_AOUT", "UNKNOWN_SLOT",
]
