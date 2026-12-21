"""The ACE tool change's contract between the NGC, HAL and the backend.

``M640 P<slot>`` (``machine_config/m_codes/ace_change.ngc``) parks, cuts
and then asks the machine backend (``services.filament.AceService``) for
the filament change over HAL — LinuxCNC's motion I/O, netted to the
``webgui`` component in ``webgui_connections.hal``:

    M68 E<SLOT_AOUT> Q<slot>   motion.analog-out-NN  -> webgui.ace-slot     (-1: unload only)
    M64 P<REQUEST_DOUT>        motion.digital-out-NN -> webgui.ace-request  (rising edge: go)
    M66 P<DONE_DIN> L3         webgui.ace-done       -> motion.digital-in-NN
                               webgui.ace-error      -> motion.digital-in-NN (with done: it failed)
    M65 P<REQUEST_DOUT>        request low: the backend clears done / error

The explicit M-codes (``ace_ops.ngc``, one shared hand-over) send an
operation on ``OP_AOUT`` -> ``webgui.ace-op`` with the same request:

    0  change to the slot (M640, the whole tool change)
    1  unload the loaded slot (M641)
    2  load slot P (M642: to the toolhead sensor, then feed assist / buffer)
    3  feed slot P to the toolhead sensor only (M643)
    4  feed assist / buffer for the loaded slot on (P1) or off (P0) (M644)

``webgui.ace-enable`` is ``halui.machine.is-on`` (out of E-stop and the
machine on): while it is FALSE the backend halts the unit, aborts a change
and refuses every move.

``webgui.ace-current`` is the loaded slot (-1 none, -2 unknown) for the
NGC's "already loaded" check. motmod's default 4 digital / 4 analog
channels are enough; the ACE takes the top ones.
"""
# @intent-file:INT-0029 The ACE tool change is an M640 NGC contract over HAL pins with the backend
from __future__ import annotations

REQUEST_DOUT = 3
SLOT_AOUT = 3
OP_AOUT = 2
DONE_DIN = 3
ERROR_DIN = 2

PIN_REQUEST = "ace-request"
PIN_SLOT = "ace-slot"
PIN_DONE = "ace-done"
PIN_ERROR = "ace-error"
PIN_CURRENT = "ace-current"
PIN_ENABLE = "ace-enable"
PIN_OP = "ace-op"
ENABLE_SOURCE = "halui.machine.is-on"

NO_SLOT = -1
UNKNOWN_SLOT = -2

M_CODE = "M640"
REMAP = f"REMAP={M_CODE} modalgroup=10 argspec=P ngc=ace_change"

OP_CHANGE, OP_UNLOAD, OP_LOAD, OP_FEED, OP_ASSIST = 0, 1, 2, 3, 4
#: M-code -> (operation, NGC file, argspec)
OP_CODES = {
    "M641": (OP_UNLOAD, "ace_unload", ""),
    "M642": (OP_LOAD, "ace_load", "P"),
    "M643": (OP_FEED, "ace_feed", "P"),
    "M644": (OP_ASSIST, "ace_assist", "P"),
}
REMAPS = [REMAP, *(f"REMAP={code} modalgroup=10{f' argspec={spec}' if spec else ''} ngc={ngc}"
                   for code, (_, ngc, spec) in OP_CODES.items())]

__all__ = [
    "DONE_DIN", "ENABLE_SOURCE", "ERROR_DIN", "OP_AOUT", "OP_ASSIST", "OP_CHANGE", "OP_CODES",
    "OP_FEED", "OP_LOAD", "OP_UNLOAD", "PIN_OP", "REMAPS", "M_CODE", "NO_SLOT", "PIN_CURRENT", "PIN_DONE", "PIN_ENABLE", "PIN_ERROR", "PIN_REQUEST", "PIN_SLOT",
    "REMAP", "REQUEST_DOUT", "SLOT_AOUT", "UNKNOWN_SLOT",
]
