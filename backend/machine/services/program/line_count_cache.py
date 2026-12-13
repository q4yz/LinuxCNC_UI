"""Backend line-count cache.

Real LinuxCNC's ``linuxcnc.stat`` object exposes ``current_line``
and ``motion_line`` but never a total-line counter — the
interpreter does not know how many lines the loaded file has
until something counts them. We count the file once at
``program_open`` time and stash the result here so the snapshot
endpoint (``routers/base_thread.py``) and the dedicated progress
endpoint (``modules/program/router.py``) can both answer without
re-reading the file on every poll.

The cache is process-local and intentionally tiny: only the
currently loaded file is meaningful, but the router does not
enforce single-entry state so a multi-file batch remains
representable. ``unregister_all`` drops the entire map so the
aborts / unloads paths can clear the slate without enumerating
individual keys.

Concurrency: the cache is mutated from the synchronous
``load_program`` / ``unload_program`` paths and read from the
HTTP request thread / WebSocket loop. Python's GIL makes each
``dict[k] = v`` and ``dict.get`` atomic, so no lock is required —
a stale or partial value would only surface a wrong ``total_lines``
for at most one tick of the 1 Hz snapshot, and the next load
overwrites it anyway.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict

logger = logging.getLogger("backend.services.program.line_count_cache")

# Absolute file path -> line count.
_CACHE: Dict[str, int] = {}


# @intent:INT-0066 The program lifecycle and its progress are owned by ProgramService
def register(path: str, count: int) -> None:
    """Cache the line count for ``path``.

    Called from :func:`program.router.load_program`
    after the interpreter has committed ``stat.file``. We trust the
    caller's count rather than re-reading the file here so the
    hot path stays in the program router.
    """
    if not path:
        return
    _CACHE[path] = max(0, int(count))


# @intent:INT-0066 The program lifecycle and its progress are owned by ProgramService
def lookup(path: str) -> int:
    """Return the cached line count for ``path`` or ``0`` if absent.

    A missing / empty path returns ``0`` so callers can blindly feed
    ``stat.file`` into this helper without a None check.
    """
    if not path:
        return 0
    return _CACHE.get(path, 0)


# @intent:INT-0066 The program lifecycle and its progress are owned by ProgramService
def unregister_all() -> None:
    """Drop every cached line count.

    Called from :func:`program.router.unload_program`
    (and any abort path) so a follow-up ``/progress`` hit cannot
    surface a stale total for a file that is no longer loaded.
    """
    _CACHE.clear()


# @intent:INT-0066 The program lifecycle and its progress are owned by ProgramService
def count_lines(path: str) -> int:
    """Count the lines in ``path`` for use at ``register`` time.

    Streams in 64 KiB binary chunks so loading a multi-megabyte program
    never allocates the full text or a list of line strings in memory.
    Swallows ``OSError`` and returns ``0`` so a missing / unreadable file
    fails soft (the frontend's progress bar stays at 0 %).
    """
    lines = 0
    last_byte: int | None = None
    try:
        with Path(path).open("rb") as fp:
            while chunk := fp.read(65_536):
                lines += chunk.count(b"\n")
                last_byte = chunk[-1]
    except OSError as exc:
        logger.warning("Could not count lines in %s: %s", path, exc)
        return 0
    if last_byte is None:
        return 0
    return lines if last_byte == 10 else lines + 1


__all__ = ["register", "lookup", "unregister_all", "count_lines"]
