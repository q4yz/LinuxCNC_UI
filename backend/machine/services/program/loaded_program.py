"""The program the operator has loaded — ``""`` when none."""
from __future__ import annotations

from pathlib import Path
from typing import Any


# @intent:INT-0257 The program the operator has loaded — "" when none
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


# @intent:INT-0257 The program the operator has loaded — "" when none
def loaded_file(stat: Any) -> str:
    """``stat.file``, or ``""`` for no file / the empty program."""
    path = str(getattr(stat, "file", "") or "") if stat is not None else ""
    return "" if is_empty_program(path) else path


__all__ = ["is_empty_program", "loaded_file"]
