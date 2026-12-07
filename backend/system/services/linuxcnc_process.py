"""LinuxCNC `/proc` process discovery, session ownership classification,
and failed-session error-dialog cleanup.

Extracted from ``MachineLifecycleService.py`` with zero circular imports.
Stdlib modules (``os``, ``subprocess``, ``time``) are imported as modules
(never via ``from ... import``) so tests monkeypatching ``os.kill``,
``subprocess.run``, or ``time.sleep`` transparently intercept calls here.
"""
from __future__ import annotations

import logging
import os
import signal
import subprocess
import time
from pathlib import Path
from typing import Callable, List, Literal, Optional

logger = logging.getLogger("backend.system.machine_lifecycle")

#: LinuxCNC session process names — mirrors the guard in
#: ``scripts/update.sh`` (linuxcnc/emc) plus the background daemons a
#: session spawns (milltask, linuxcncsvr).
PROCESS_PATTERNS: tuple[str, ...] = ("linuxcnc", "emc", "milltask", "linuxcncsvr")

#: One ``pgrep -x`` pattern for every session process name (``-x``
#: anchors the whole alternation, so ``emc`` never matches ``emcsvr``).
_PGREP_PATTERN = "|".join(PROCESS_PATTERNS)

SessionOwner = Literal["ui", "external"]

#: The Tk dialog LinuxCNC's launcher shows a failed session in
#: (``ErrorCheck`` in ``/usr/bin/linuxcnc``): with ``DISPLAY`` set and no
#: tty — exactly how this service starts it — a start that fails (a HAL
#: file error, ``remora-upload --sync`` without a reply from the board)
#: opens it on the machine's screen and the launcher waits until someone
#: closes it. Until then the session counted as "running" (the launcher
#: is still a live ``linuxcnc`` process), start() refused with "already
#: running" and stop() ended in SIGKILL (bash defers SIGINT / SIGTERM
#: while it waits for the dialog). The error text is in the console log.
_ERROR_DIALOG = "show_errors.tcl"
_ERROR_DIALOG_EXIT_SECONDS = 3.0


# @intent:INT-0080 LinuxCNC runs as a supervised session the system service can find, log and clean up
def is_zombie(pid: int) -> bool:
    """``True`` for an exited-but-unreaped process.

    ``pgrep`` lists zombies too. A LinuxCNC that quit or crashed stays a
    zombie named ``linuxcnc`` until its parent reaps it, and reporting
    it as "running" made the UI wait forever and ``stop()`` escalate to
    SIGKILL against a process that no longer exists. Reads the state
    field of ``/proc/<pid>/stat``; without ``/proc`` nothing is a zombie.
    """
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    # ``pid (comm) S ...`` — comm may contain spaces/parens, so split
    # after the *last* closing parenthesis.
    rest = stat.rpartition(")")[2].split()
    return bool(rest) and rest[0] == "Z"


# @intent:INT-0080 LinuxCNC runs as a supervised session the system service can find, log and clean up
def cmdline(pid: int) -> List[str]:
    """``/proc/<pid>/cmdline`` split into arguments; ``[]`` when unreadable."""
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return []
    return [arg.decode("utf-8", errors="replace") for arg in raw.split(b"\0") if arg]


# @intent:INT-0080 LinuxCNC runs as a supervised session the system service can find, log and clean up
def running_inis(
    pids: List[int],
    *,
    read_cmdline: Callable[[int], List[str]] = cmdline,
) -> List[str]:
    """The INI files the given session processes were started with.

    ``linuxcnc [-r] <ini>`` carries it as an argument, ``milltask`` /
    ``linuxcncsvr`` as ``-ini <ini>`` — every ``*.ini`` argument counts.
    """
    inis = {
        arg
        for pid in pids
        for arg in read_cmdline(pid)
        if arg.lower().endswith(".ini")
    }
    return sorted(inis)


# @intent:INT-0080 LinuxCNC runs as a supervised session the system service can find, log and clean up
def is_ui_ini(ini: str) -> bool:
    """An INI under ``machine_config/machines/`` — a machine generated for
    this UI, whose session loads the ``webgui`` machine backend
    (``postgui_call_list.hal``). Call-time path lookup so tests can
    repoint ``MACHINES_DIR``."""
    from domain_file_services.paths import MACHINES_DIR

    try:
        Path(ini).resolve().relative_to(Path(MACHINES_DIR).resolve())
    except (ValueError, OSError):
        return False
    return True


# @intent:INT-0080 LinuxCNC runs as a supervised session the system service can find, log and clean up
def session_owner(
    pids: List[int],
    *,
    get_running_inis: Callable[[List[int]], List[str]] = running_inis,
    check_ui_ini: Callable[[str], bool] = is_ui_ini,
) -> Optional[SessionOwner]:
    """Who runs the LinuxCNC session: ``ui`` (one of this UI's machine
    INIs), ``external`` (any other INI — LinuxCNC started from another
    desktop / terminal / config, with no machine backend for this UI),
    ``None`` when nothing runs.

    Decided by the INI, not by "did this service start it", so it
    survives a system-service restart. A session whose INI cannot be
    read counts as ``external``: the UI cannot talk to it either way.
    """
    if not pids:
        return None
    inis = get_running_inis(pids)
    return "ui" if inis and all(check_ui_ini(ini) for ini in inis) else "external"


# @intent:INT-0080 LinuxCNC runs as a supervised session the system service can find, log and clean up
def linuxcnc_pids(
    *,
    check_zombie: Callable[[int], bool] = is_zombie,
) -> List[int]:
    """Return the pids of every live LinuxCNC session process.

    One ``pgrep -x`` call for all :data:`PROCESS_PATTERNS` (no
    privileges needed); zombies are dropped (see :func:`is_zombie`).
    When ``pgrep`` is unavailable (non-Linux dev machine) the probe
    reports "not running" instead of failing.
    """
    try:
        result = subprocess.run(
            ["pgrep", "-x", _PGREP_PATTERN],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return []
    if result.returncode != 0:
        return []
    pids = {int(line) for line in result.stdout.split() if line.isdigit()}
    return sorted(pid for pid in pids if not check_zombie(pid))


# @intent:INT-0080 LinuxCNC runs as a supervised session the system service can find, log and clean up
def error_dialog_pids() -> List[int]:
    """Pids of LinuxCNC's failed-session dialog (``[]`` when none / no ``pgrep``)."""
    try:
        result = subprocess.run(
            ["pgrep", "-f", _ERROR_DIALOG],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return []
    if result.returncode != 0:
        return []
    return sorted({int(line) for line in result.stdout.split() if line.isdigit()})


# @intent:INT-0080 LinuxCNC runs as a supervised session the system service can find, log and clean up
def close_error_dialogs(
    *,
    get_dialog_pids: Callable[[], List[int]] = error_dialog_pids,
    get_linuxcnc_pids: Callable[[], List[int]] = linuxcnc_pids,
    console_log: Optional[Path] = None,
) -> bool:
    """Close the failed-session dialog so the launcher exits; ``True``
    when one was open. Waits briefly for the launcher to finish, then
    the session reads as stopped."""
    dialogs = get_dialog_pids()
    if not dialogs:
        return False
    logger.warning(
        "LinuxCNC failed to start and its launcher waits on the error dialog (pids %s): "
        "closing it, the error is in %s.",
        dialogs,
        console_log,
    )
    for pid in dialogs:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        except OSError as exc:
            logger.warning("closing the LinuxCNC error dialog (pid %s) failed: %s", pid, exc)
    deadline = time.monotonic() + _ERROR_DIALOG_EXIT_SECONDS
    while get_linuxcnc_pids() and time.monotonic() < deadline:
        time.sleep(0.1)
    return True


__all__ = [
    "PROCESS_PATTERNS",
    "SessionOwner",
    "_ERROR_DIALOG",
    "_ERROR_DIALOG_EXIT_SECONDS",
    "_PGREP_PATTERN",
    "close_error_dialogs",
    "cmdline",
    "error_dialog_pids",
    "is_ui_ini",
    "is_zombie",
    "linuxcnc_pids",
    "running_inis",
    "session_owner",
]
