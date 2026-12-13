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


#: ``/proc/self/oom_score_adj`` (a module constant so tests can repoint it).
OOM_SCORE_ADJ = Path("/proc/self/oom_score_adj")

#: How much more likely the UI service is to be killed under memory
#: pressure than the LinuxCNC session it started (range -1000..1000).
UI_OOM_SCORE_ADJ = 500

#: The value this process had before :func:`deprioritise_ui_for_oom`,
#: restored in every LinuxCNC session (``None`` until it ran).
_SESSION_OOM_SCORE_ADJ: Optional[bytes] = None


# @intent:INT-0080 LinuxCNC runs as a supervised session the system service can find, log and clean up
def deprioritise_ui_for_oom(score: int = UI_OOM_SCORE_ADJ, path: Optional[Path] = None) -> bool:
    """Make the system service the OOM killer's first choice.

    On a 1-2 GB board a large upload or conversion can run memory out;
    the kernel then kills the process with the highest score, and that
    must be the UI, never a LinuxCNC session in the middle of a print.
    Raising one's own ``oom_score_adj`` needs no privilege; the old
    value is kept so :func:`restore_session_oom_score` hands it back to
    LinuxCNC (lowering back to the inherited value is allowed too).
    ``True`` when the score was raised.
    """
    global _SESSION_OOM_SCORE_ADJ
    target = path or OOM_SCORE_ADJ
    try:
        current = target.read_bytes().strip()
        if int(current) >= score:
            return False
        target.write_text(f"{score}\n", encoding="ascii")
    except (OSError, ValueError) as exc:
        logger.info("Could not raise the UI's OOM score (%s); LinuxCNC keeps the same priority.", exc)
        return False
    _SESSION_OOM_SCORE_ADJ = current
    logger.info("UI OOM score raised from %s to %s (LinuxCNC keeps %s).", current.decode(), score, current.decode())
    return True


# @intent:INT-0080 LinuxCNC runs as a supervised session the system service can find, log and clean up
def restore_session_oom_score() -> None:
    """``preexec_fn`` of the LinuxCNC launcher: give the session (and
    every process it starts) the score the UI had before it raised its
    own. Runs in the forked child, so only raw ``os`` calls; errors are
    ignored (the session then shares the UI's score, as before)."""
    value = _SESSION_OOM_SCORE_ADJ
    if value is None:
        return
    try:
        fd = os.open(str(OOM_SCORE_ADJ), os.O_WRONLY)
    except OSError:
        return
    try:
        os.write(fd, value)
    except OSError:
        pass
    finally:
        os.close(fd)


# @intent:INT-0080 LinuxCNC runs as a supervised session the system service can find, log and clean up
def process_name(pid: int) -> str:
    """``/proc/<pid>/comm``; ``""`` when unreadable."""
    try:
        return Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


# @intent:INT-0080 LinuxCNC runs as a supervised session the system service can find, log and clean up
def launcher_running(
    pids: List[int],
    *,
    read_name: Optional[Callable[[int], str]] = None,
) -> bool:
    """Whether the ``linuxcnc`` launcher of a session is among ``pids``.

    The launcher is the session: once it has exited, the helpers that
    are still there (milltask, linuxcncsvr, a hung loadusr) are only
    leftovers. Unknown names count as a launcher, so nothing is ever
    cleared on a guess.
    """
    read = read_name or process_name
    names = [read(pid) for pid in pids]
    return any(name in ("linuxcnc", "") for name in names)
