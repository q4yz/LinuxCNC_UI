"""Log line tagging, bounded tail reading, and merged multi-source console
log formatting for ``MachineLifecycleService``.

Extracted from ``MachineLifecycleService.py`` with zero circular imports.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, TypeAlias

from core.ui_log import LINUXCNC_PREFIX, UI_PREFIX
from domain_file_services import paths

logger = logging.getLogger("backend.system.machine_lifecycle")

#: Console log for started LinuxCNC sessions (repository root).
REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONSOLE_LOG = REPO_ROOT / "logs" / "linuxcnc_console.log"

#: The console log is rotated at a session start once it is this big;
#: two old files are kept (``.1``, ``.2``). It grew to 185 MB on a CB1.
CONSOLE_LOG_MAX_BYTES = 10 * 1024 * 1024
CONSOLE_LOG_BACKUPS = 2

#: LinuxCNC's own launcher redirects its stdout/stderr to these two
#: files under the user's home directory the moment it decides it's
#: not talking to an interactive terminal — which is exactly our
#: case, since we spawn it detached.
DEFAULT_HOME_PRINT_LOG = Path.home() / "linuxcnc_print.txt"
DEFAULT_HOME_DEBUG_LOG = Path.home() / "linuxcnc_debug.txt"

#: The system service's own application log (``core.ui_log``).
DEFAULT_UI_SYSTEM_LOG = paths.UI_SYSTEM_LOG_FILE

#: Bytes read from the tail of each log source per request — caps
#: memory when a log has accumulated many sessions' worth of output.
LOG_TAIL_MAX_BYTES = 512 * 1024

#: Lines of console-log tail folded into the crash error message so
#: an immediate failure (bad INI, realtime error, ...) is visible in
#: the UI without a separate log request.
CRASH_LOG_LINES = 30

#: (header label, file, line tag function) of one section of the log.
LogSource: TypeAlias = tuple[str, Path, Callable[[str], str]]


# @intent:INT-0080 LinuxCNC runs as a supervised session the system service can find, log and clean up
def tag_linuxcnc_line(line: str) -> str:
    """``LinuxCNC: `` in front of a LinuxCNC log line the UI did not
    tag itself (``UI: ``, ``core.ui_log``); blank lines stay blank."""
    if not line.strip() or line.startswith(UI_PREFIX):
        return line
    return LINUXCNC_PREFIX + line


# @intent:INT-0080 LinuxCNC runs as a supervised session the system service can find, log and clean up
def tag_ui_line(line: str) -> str:
    """``UI: `` in front of a line of the UI's own log file."""
    return f"{UI_PREFIX}{line}" if line.strip() else line


# @intent:INT-0080 LinuxCNC runs as a supervised session the system service can find, log and clean up
def linuxcnc_sources(
    console_log: Path = DEFAULT_CONSOLE_LOG,
    home_print_log: Path = DEFAULT_HOME_PRINT_LOG,
    home_debug_log: Path = DEFAULT_HOME_DEBUG_LOG,
) -> List[LogSource]:
    """LinuxCNC's output: three files, because we don't control which
    one gets the error text (see :meth:`MachineLifecycleService.console_log`)."""
    return [
        ("logs/linuxcnc_console.log (this UI's own tee)", console_log, tag_linuxcnc_line),
        ("~/linuxcnc_print.txt (LinuxCNC's stdout)", home_print_log, tag_linuxcnc_line),
        ("~/linuxcnc_debug.txt (LinuxCNC's debug/error log)", home_debug_log, tag_linuxcnc_line),
    ]


# @intent:INT-0080 LinuxCNC runs as a supervised session the system service can find, log and clean up
def read_log_tail(path: Path, max_bytes: int = LOG_TAIL_MAX_BYTES) -> Optional[str]:
    """Last ``max_bytes`` bytes of ``path`` (seeking from the end so a
    log grown across many sessions is never loaded into memory in full),
    or ``None`` when it doesn't exist."""
    if not path.is_file():
        return None
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - max_bytes))
            raw = fh.read()
        return raw.decode("utf-8", errors="replace")
    except OSError as exc:
        logger.warning("Could not read log %s: %s", path, exc)
        return None


# @intent:INT-0080 LinuxCNC runs as a supervised session the system service can find, log and clean up
def merged_tail(
    sources: List[LogSource],
    lines: int,
    *,
    reader: Optional[Callable[[Path], Optional[str]]] = None,
    max_bytes: int = LOG_TAIL_MAX_BYTES,
) -> Dict[str, Any]:
    """The last ``lines`` lines of every source that exists (each
    through its tag function), under a header naming it; ``path``
    is the first source."""
    read_fn = reader if reader is not None else (lambda p: read_log_tail(p, max_bytes=max_bytes))
    sections: List[str] = []
    any_exists = False
    for label, path, tag in sources:
        text = read_fn(path)
        if text is None:
            continue
        any_exists = True
        tail_lines = [tag(line) for line in text.splitlines()[-max(1, lines):]] if text else []
        sections.append(f"--- {label} ---\n" + ("\n".join(tail_lines) or "(empty)"))

    return {
        "path": str(sources[0][1]),
        "exists": any_exists,
        "log": "\n\n".join(sections),
    }


__all__ = [
    "CRASH_LOG_LINES",
    "DEFAULT_CONSOLE_LOG",
    "DEFAULT_HOME_DEBUG_LOG",
    "DEFAULT_HOME_PRINT_LOG",
    "DEFAULT_UI_SYSTEM_LOG",
    "LOG_TAIL_MAX_BYTES",
    "LogSource",
    "REPO_ROOT",
    "linuxcnc_sources",
    "merged_tail",
    "read_log_tail",
    "tag_linuxcnc_line",
    "tag_ui_line",
]


# @intent:INT-0080 LinuxCNC runs as a supervised session the system service can find, log and clean up
def rotate_if_large(
    path: Path, max_bytes: int = CONSOLE_LOG_MAX_BYTES, backups: int = CONSOLE_LOG_BACKUPS
) -> bool:
    """Move ``path`` to ``path.1`` (``.1`` to ``.2`` ...) once it is
    ``max_bytes`` or more; ``True`` when it was rotated. Called before a
    session opens the log, so no writer holds the old file. A rotation
    that fails only costs the rotation."""
    try:
        if path.stat().st_size < max_bytes:
            return False
        for index in range(backups - 1, 0, -1):
            older = path.with_name(f"{path.name}.{index}")
            if older.exists():
                os.replace(older, path.with_name(f"{path.name}.{index + 1}"))
        os.replace(path, path.with_name(f"{path.name}.1"))
    except OSError:
        return False
    logger.info("Rotated %s (over %d bytes).", path, max_bytes)
    return True
