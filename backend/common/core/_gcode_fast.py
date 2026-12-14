"""ctypes bindings for ``_gcode_fast.so`` (compiled from ``_gcode_fast.c``).

``ctypes.CDLL`` releases the Python GIL for the duration of each C call,
so background upload conversions do not block FastAPI request handling.
When ``_gcode_fast.so`` is not built (or ``LINUXCNC_UI_DISABLE_C_CONVERTER``
is set), :data:`AVAILABLE` is ``False`` and callers fall back to the
pure-Python implementations transparently.
"""
from __future__ import annotations

import ctypes
import logging
import os
from pathlib import Path
from typing import Iterable, Sequence

from models.machineconfig.HardwareJsonModels import AdaptivePurge, FirmwareRetraction

logger = logging.getLogger(__name__)

_LIB_PATH = Path(__file__).with_name("libgcode_fast.so")
_lib: ctypes.CDLL | None = None


def _load_library() -> ctypes.CDLL | None:
    if os.environ.get("LINUXCNC_UI_DISABLE_C_CONVERTER", "").strip() in ("1", "true", "yes"):
        return None
    if not _LIB_PATH.is_file():
        return None
    try:
        lib = ctypes.CDLL(str(_LIB_PATH))
    except OSError as exc:
        logger.warning("Could not load %s; falling back to pure-Python G-code converter: %s", _LIB_PATH.name, exc)
        return None

    lib.gcode_free.argtypes = [ctypes.c_void_p]
    lib.gcode_free.restype = None

    lib.gcode_convert.argtypes = [
        ctypes.c_char_p, ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_char_p), ctypes.c_int,
        ctypes.POINTER(ctypes.c_char_p), ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int, ctypes.c_double, ctypes.c_double, ctypes.c_double, ctypes.c_double,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int, ctypes.c_double,
        ctypes.c_int, ctypes.c_double, ctypes.c_double, ctypes.c_double, ctypes.c_double, ctypes.c_double,
        ctypes.c_int, ctypes.c_double, ctypes.c_double, ctypes.c_double, ctypes.c_double,
        ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t),
        ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t),
    ]
    lib.gcode_convert.restype = ctypes.c_int

    lib.gcode_merge_short_moves.argtypes = [
        ctypes.c_char_p, ctypes.c_size_t, ctypes.c_double,
        ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t),
    ]
    lib.gcode_merge_short_moves.restype = ctypes.c_int
    return lib


_lib = _load_library()
AVAILABLE: bool = _lib is not None


def _c_str_array(items: Iterable[str]) -> tuple[ctypes.Array | None, int]:
    encoded = [s.lower().encode("utf-8") for s in items]
    if not encoded:
        return None, 0
    arr = (ctypes.c_char_p * len(encoded))(*encoded)
    return arr, len(encoded)


def convert_fast(
    text: str,
    macro_names: Iterable[str] = (),
    led_names: Sequence[str] = (),
    part_fans: int | None = None,
    retraction: FirmwareRetraction | None = None,
    tool_slots: int | None = None,
    velocity_extrusion: bool = False,
    merge_moves: bool = True,
    merge_tolerance: float = 0.02,
    purge: AdaptivePurge | None = None,
    bed: tuple[float, float, float, float] | None = None,
) -> tuple[str, list[str]]:
    """Run ``gcode_convert`` in C; returns ``(converted_text, notes)``."""
    assert _lib is not None
    raw_bytes = text.encode("utf-8")
    macros_arr, n_macros = _c_str_array(macro_names)
    leds_arr, n_leds = _c_str_array(led_names)

    has_ret = 1 if retraction is not None else 0
    ret_len = float(retraction.retract_length) if retraction is not None else 0.0
    ret_spd = float(retraction.retract_speed) if retraction is not None else 0.0
    unret_ext = float(retraction.unretract_extra_length) if retraction is not None else 0.0
    unret_spd = float(retraction.unretract_speed) if retraction is not None else 0.0

    has_purge = 1 if purge is not None else 0
    p_height = float(purge.purge_height) if purge is not None else 0.8
    p_margin = float(purge.purge_margin) if purge is not None else 10.0
    p_amount = float(purge.purge_amount) if purge is not None else 30.0
    p_flow = float(purge.flow_rate) if purge is not None else 12.0
    p_tip = float(purge.tip_distance) if purge is not None else 0.0

    has_bed = 1 if bed is not None else 0
    bx0, by0, bx1, by1 = (float(bed[0]), float(bed[1]), float(bed[2]), float(bed[3])) if bed is not None else (0.0, 0.0, 0.0, 0.0)

    out_text_ptr = ctypes.c_void_p()
    out_text_len = ctypes.c_size_t()
    out_notes_ptr = ctypes.c_void_p()
    out_notes_len = ctypes.c_size_t()

    rc = _lib.gcode_convert(
        raw_bytes, len(raw_bytes),
        macros_arr, n_macros,
        leds_arr, n_leds,
        -1 if part_fans is None else int(part_fans),
        has_ret, ret_len, ret_spd, unret_ext, unret_spd,
        -1 if tool_slots is None else int(tool_slots),
        1 if velocity_extrusion else 0,
        1 if merge_moves else 0, float(merge_tolerance),
        has_purge, p_height, p_margin, p_amount, p_flow, p_tip,
        has_bed, bx0, by0, bx1, by1,
        ctypes.byref(out_text_ptr), ctypes.byref(out_text_len),
        ctypes.byref(out_notes_ptr), ctypes.byref(out_notes_len),
    )
    if rc != 0:
        raise RuntimeError(f"gcode_convert failed with status {rc}")

    try:
        out_text = ctypes.string_at(out_text_ptr.value, out_text_len.value).decode("utf-8") if out_text_ptr.value else ""
        notes_raw = ctypes.string_at(out_notes_ptr.value, out_notes_len.value).decode("utf-8") if out_notes_ptr.value and out_notes_len.value else ""
        notes = notes_raw.split("\n") if notes_raw else []
        return out_text, notes
    finally:
        if out_text_ptr.value:
            _lib.gcode_free(out_text_ptr)
        if out_notes_ptr.value:
            _lib.gcode_free(out_notes_ptr)


def merge_short_moves_fast(lines: list[str], tolerance: float) -> tuple[dict[int, str], set[int]]:
    """Run ``gcode_merge_short_moves`` in C; returns ``(replace, drop)``."""
    assert _lib is not None
    if not lines:
        return {}, set()
    # Join with \n; trailing \n ensures empty trailing line is preserved by split_input_lines.
    raw_bytes = ("\n".join(lines) + "\n").encode("utf-8")
    out_ops_ptr = ctypes.c_void_p()
    out_ops_len = ctypes.c_size_t()

    rc = _lib.gcode_merge_short_moves(
        raw_bytes, len(raw_bytes), float(tolerance),
        ctypes.byref(out_ops_ptr), ctypes.byref(out_ops_len),
    )
    if rc != 0:
        raise RuntimeError(f"gcode_merge_short_moves failed with status {rc}")

    try:
        ops_str = ctypes.string_at(out_ops_ptr.value, out_ops_len.value).decode("utf-8") if out_ops_ptr.value and out_ops_len.value else ""
    finally:
        if out_ops_ptr.value:
            _lib.gcode_free(out_ops_ptr)

    replace: dict[int, str] = {}
    drop: set[int] = set()
    if ops_str:
        for entry in ops_str.splitlines():
            if entry.startswith("D "):
                drop.add(int(entry[2:]))
            elif entry.startswith("R "):
                rest = entry[2:]
                sp = rest.find(" ")
                replace[int(rest[:sp])] = rest[sp + 1:]
    return replace, drop


__all__ = ["AVAILABLE", "convert_fast", "merge_short_moves_fast"]
