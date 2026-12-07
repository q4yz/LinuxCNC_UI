"""The program the operator has loaded — ``""`` when none.

LinuxCNC always keeps *some* file open: "unload" opens
``nc_files/EmptyProgram.ngc`` (``ProgramFileService.EMPTY_PROGRAM``, the
``/program/unload`` route). That file is a workaround, never the
operator's program: everything that reports or checks "the loaded file"
(the state's LOADED / IDLE, the progress and telemetry, the start guard,
the agent's summary, macros' ``m.state``) goes through
:func:`loaded_file`, so the machine looks idle with no file loaded.
``stat.file`` itself stays the truth for "did LinuxCNC open what I asked"
(``ProgramService._await_load``).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any


# @intent:INT-0066 The program lifecycle and its progress are owned by ProgramService
def is_empty_program(path: str) -> bool:
    """``path`` is the UI's EmptyProgram.ngc (in the nc_files root)."""
    if not path:
        return False
    from domain_file_services import ProgramFileService
    from domain_file_services import paths

    candidate = Path(path)
    if candidate.name != ProgramFileService.EMPTY_PROGRAM:
        return False
    try:
        return candidate.resolve().parent == Path(paths.NC_FILES_DIR).resolve()
    except OSError:
        return False


# @intent:INT-0066 The program lifecycle and its progress are owned by ProgramService
def loaded_file(stat: Any) -> str:
    """``stat.file``, or ``""`` for no file / the empty program."""
    path = str(getattr(stat, "file", "") or "") if stat is not None else ""
    return "" if is_empty_program(path) else path


__all__ = ["is_empty_program", "loaded_file"]
