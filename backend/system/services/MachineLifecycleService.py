"""Machine process lifecycle — the system service's process supervisor.

The system service is the always-running half of the backend split,
so it owns the LinuxCNC *process* lifecycle: detecting whether a
``linuxcnc`` session is alive, starting the default machine's INI,
stopping the session again, and remembering which machine is the
"default" (the one generic "Start machine" buttons launch).

The default machine is persisted in
``machine_config/default_machine.json`` and points at a machine
folder under ``machine_config/machines/`` whose INI lives at
``<machine>/config/machine.ini`` (or ``configs/machine.ini`` for
generator output). ``machine_config/active/`` and
``machine_config/ready_for_deploy/`` are gone entirely — every
consumer (this service, ``HardwareConfigService``, the mock hardware
layer) reads a machine's files directly out of its own
``machines/<name>/`` folder now, addressed by name, not by a
separate copy step.

Starting literally runs the console command::

    linuxcnc -r <machine_config/machines/<default>/config/machine.ini>

The ``-r`` flag (see ``linuxcnc(1)``) disables LinuxCNC's own default
behaviour of redirecting its stdout/stderr to
``~/linuxcnc_print.txt`` / ``~/linuxcnc_debug.txt`` whenever stdin
isn't a tty — true for every detached session we spawn — so its
output (including a crash's error text) actually reaches the fds we
gave it instead of vanishing into those two files. The process is
spawned detached (``start_new_session=True``) with its stdout+stderr
tee'd into ``logs/linuxcnc_console.log`` at the repository root and
``DISPLAY`` inherited (defaulting to ``:0`` so the LinuxCNC GUI opens
on the machine's console display). The launch command can be
overridden with the ``LINUXCNC_START_COMMAND`` env var using a
``{ini}`` placeholder, e.g. ``"xterm -e linuxcnc -r {ini}"`` — an
override that drops ``-r`` falls back on
:meth:`MachineLifecycleService.console_log` also reading those two
home-directory files directly. ``_build_command`` additionally
prefixes ``stdbuf -oL -eL`` when available — see its docstring for
why a hard LinuxCNC abort can still lose buffered output even with
``-r`` in place.

:meth:`MachineLifecycleService.console_log` surfaces the tail of
every known LinuxCNC log to the UI (``GET
/api/v1/system/machine/log``) so an operator can see why a session
failed without shell access. An immediate crash (``start()``
returning within the 0.5s poll window) folds the merged tail straight
into the raised error, since that is the most common "it just won't
start" case.
"""
from __future__ import annotations

import json
import logging
import os
import shlex
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import IO, Any, Callable, Dict, Iterator, List, Literal, Optional
from contextlib import contextmanager

from core.atomic_json import atomic_write_json
from core.ui_log import LINUXCNC_PREFIX, UI_PREFIX
from exceptions import BadRequestError, ConflictError, NotFoundError

from domain_file_services import get_machine_service, paths
from services import lifecycle_logs as _logs
from services.lifecycle_logs import LogSource as _LogSource
from services import linuxcnc_process as _proc
from services.RemoraBoardUploader import RemoraBoardUploader
from services.linuxcnc_process import (
    PROCESS_PATTERNS,
    SessionOwner,
    _ERROR_DIALOG,
    _ERROR_DIALOG_EXIT_SECONDS,
    _PGREP_PATTERN,
    cmdline as _cmdline,
    error_dialog_pids,
    is_ui_ini as _is_ui_ini,
    is_zombie as _is_zombie,
)

logger = logging.getLogger("backend.system.machine_lifecycle")

#: Console log for started LinuxCNC sessions (repository root).
_REPO_ROOT = _logs.REPO_ROOT
_CONSOLE_LOG = _logs.DEFAULT_CONSOLE_LOG

#: LinuxCNC's own launcher redirects its stdout/stderr to these two
#: files under the user's home directory when detached.
_HOME_PRINT_LOG = _logs.DEFAULT_HOME_PRINT_LOG
_HOME_DEBUG_LOG = _logs.DEFAULT_HOME_DEBUG_LOG

#: The system service's own application log (``core.ui_log``).
_UI_SYSTEM_LOG = _logs.DEFAULT_UI_SYSTEM_LOG

#: Bytes read from the tail of each log source per request.
_LOG_TAIL_MAX_BYTES = _logs.LOG_TAIL_MAX_BYTES

#: Lines of console-log tail folded into the crash error message.
_CRASH_LOG_LINES = _logs.CRASH_LOG_LINES

#: Persisted default-machine selection, stored as
#: ``machine_config/default_machine.json`` (sibling of ``machines/``).
_DEFAULT_MACHINE_FILE_NAME = "default_machine.json"

#: Grace period (seconds) between SIGINT and SIGTERM / SIGKILL escalation.
_STOP_GRACE_SECONDS = 10.0
#: A start that arrives while a stop runs waits this long for it (SIGINT
#: grace + SIGTERM grace + SIGKILL) instead of answering 409.
_START_WAITS_FOR_STOP_SECONDS = 2 * _STOP_GRACE_SECONDS + 5.0
#: Grace per signal for the leftovers of a session whose launcher exited.
_LEFTOVER_GRACE_SECONDS = 2.0

SessionState = Literal["stopped", "starting", "running", "stopping", "uploading"]

_tag_linuxcnc_line = _logs.tag_linuxcnc_line
_tag_ui_line = _logs.tag_ui_line


# @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
def _linuxcnc_sources() -> List[_LogSource]:
    """LinuxCNC's output: three files, resolved from module globals at call time."""
    return _logs.linuxcnc_sources(_CONSOLE_LOG, _HOME_PRINT_LOG, _HOME_DEBUG_LOG)


# @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
def running_inis(pids: List[int]) -> List[str]:
    """The INI files the given session processes were started with."""
    return _proc.running_inis(pids, read_cmdline=_cmdline)


# @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
def session_owner(pids: List[int]) -> Optional[SessionOwner]:
    """Who runs the LinuxCNC session: ``ui``, ``external``, or ``None``."""
    return _proc.session_owner(
        pids,
        get_running_inis=running_inis,
        check_ui_ini=_is_ui_ini,
    )


# @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
def linuxcnc_pids() -> List[int]:
    """Return the pids of every live LinuxCNC session process."""
    return _proc.linuxcnc_pids(check_zombie=_is_zombie)


# @intent:INT-0008 Launch with linuxcnc -r and stdbuf so crash output reaches our log
def kernel_is_realtime() -> bool:
    """A PREEMPT_RT kernel (its version string says so)."""
    return "PREEMPT_RT" in os.uname().version


# @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
def close_error_dialogs() -> bool:
    """Close the failed-session dialog so the launcher exits."""
    return _proc.close_error_dialogs(
        get_dialog_pids=error_dialog_pids,
        get_linuxcnc_pids=linuxcnc_pids,
        console_log=_CONSOLE_LOG,
    )


class MachineLifecycleService:
    """Start / stop / switch the LinuxCNC machine session.

    Start, stop and switch are serialised by one lock: FastAPI runs
    these sync handlers in a thread pool, so two clicks (or two
    browsers) used to run concurrently — two ``start()`` calls both saw
    "not running" and launched two sessions. A request that arrives
    while another transition runs gets a 409 naming it instead of
    waiting (a stop can take 20 s). While a transition runs,
    :meth:`status` reports it as ``state`` (``starting`` / ``stopping``)
    so the UI can say what is happening.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._transition: Optional[SessionState] = None
        # The launcher (``linuxcnc -r``) this service started last: once
        # it has exited the session is over, whatever helper processes
        # (milltask, linuxcncsvr, a hung loadusr) are still winding down.
        self._process: Optional["subprocess.Popen[bytes]"] = None

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    def _launcher_exited(self) -> bool:
        return self._process is not None and self._process.poll() is not None

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    def _orphaned_ui_session(self, pids: List[int]) -> bool:
        """Helpers of a UI session whose launcher is gone, found when this
        service did not start it (``_process`` is ``None`` after a
        restart): the session ended while the service was down."""
        return (
            self._process is None
            and session_owner(pids) == "ui"
            and not _proc.launcher_running(pids)
        )

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    @contextmanager
    def _exclusive(self, transition: SessionState) -> Iterator[None]:
        # A start right after a stop (the UI's "stop" after a failed
        # start) waits for the stop instead of being refused.
        if transition == "starting" and self._transition == "stopping":
            acquired = self._lock.acquire(timeout=_START_WAITS_FOR_STOP_SECONDS)
        else:
            acquired = self._lock.acquire(blocking=False)
        if not acquired:
            raise ConflictError(
                f"LinuxCNC is {self._transition or 'busy'} — try again when that has finished."
            )
        self._transition = transition
        try:
            yield
        finally:
            self._transition = None
            self._lock.release()

    # ------------------------------------------------------------------ #
    # Introspection                                                       #
    # ------------------------------------------------------------------ #

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    def is_running(self) -> bool:
        return bool(linuxcnc_pids())

    # ------------------------------------------------------------------ #
    # Default machine (persisted selection)                               #
    # ------------------------------------------------------------------ #

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    def _default_machine_file(self) -> Path:
        """``machine_config/default_machine.json`` (call-time path lookup
        so tests can repoint ``MACHINE_CONFIG_DIR``)."""
        from domain_file_services.paths import MACHINE_CONFIG_DIR

        return Path(MACHINE_CONFIG_DIR) / _DEFAULT_MACHINE_FILE_NAME

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    def default_machine(self) -> Optional[str]:
        """Name of the persisted default machine, if any."""
        try:
            data = json.loads(self._default_machine_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        name = data.get("default_machine") if isinstance(data, dict) else None
        return name if isinstance(name, str) and name else None

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    def machine_ini(self, machine: str) -> Path:
        """Absolute INI path of a machine folder.

        Two layouts are accepted (first match wins):

          * ``machines/<machine>/config/machine.ini``   (manual layout)
          * ``machines/<machine>/configs/machine.ini``  (generator output)

        Raises:
            BadRequestError: ``machine`` escapes ``machines/``.
            NotFoundError: the INI exists in neither layout.
        """
        try:
            base = get_machine_service().safe_join(machine)
        except ValueError as exc:
            raise BadRequestError(str(exc)) from exc

        for relative in ("config/machine.ini", "configs/machine.ini"):
            candidate = base / relative
            if candidate.is_file():
                return candidate

        raise NotFoundError(
            f"No INI for machine '{machine}' — looked at "
            f"machines/{machine}/config/machine.ini and "
            f"machines/{machine}/configs/machine.ini."
        )

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    def default_ini(self) -> Optional[Path]:
        """INI of the persisted default machine, or ``None`` when unset
        (or the selected machine has since been deleted)."""
        name = self.default_machine()
        if not name:
            return None
        try:
            return self.machine_ini(name)
        except (NotFoundError, BadRequestError):
            return None

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    def set_default_machine(self, machine: str) -> Path:
        """Persist ``machine`` as the default ("Select as main").

        Returns the machine's INI path. Raises when the machine folder
        carries no INI (``config/`` or ``configs/`` layout) — a default
        that cannot start would only move the failure to a later, more
        confusing place.
        """
        ini = self.machine_ini(machine)
        # Atomic (temp file + replace): a crash mid-write must not leave
        # a truncated file that silently "forgets" the default machine.
        atomic_write_json(self._default_machine_file(), {"default_machine": machine})
        logger.info("Default machine set to '%s' (%s).", machine, ini)
        return ini

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    def _read_log_tail(self, path: Path) -> Optional[str]:
        """Last ``_LOG_TAIL_MAX_BYTES`` bytes of ``path``, or ``None`` when absent."""
        return _logs.read_log_tail(path, max_bytes=_LOG_TAIL_MAX_BYTES)

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    def console_log(self, lines: int = 200) -> Dict[str, Any]:
        """Tail of every known LinuxCNC log, merged.

        Three sources are checked, because we don't control which one
        actually gets LinuxCNC's error text: our own tee
        (``logs/linuxcnc_console.log``) only receives it when
        LinuxCNC treats its stdout as a plain pipe; the moment it
        decides it isn't talking to an interactive terminal (true for
        every detached session we spawn), its own launcher redirects
        to ``~/linuxcnc_print.txt`` / ``~/linuxcnc_debug.txt``
        instead, upstream of anything we can intercept. Each source
        that exists gets its own tail (last ``lines`` lines, capped at
        ``_LOG_TAIL_MAX_BYTES``) under a header naming it, so a crash
        is visible no matter which path it took.

        One log for everything, tagged per line so the UI can filter it:
        the machine backend runs inside LinuxCNC, so its lines are in
        LinuxCNC's logs — already tagged ``UI: `` at the source
        (``core.ui_log``); every other line there gets ``LinuxCNC: ``.
        The system service runs outside LinuxCNC; its own log file
        follows, every line tagged ``UI: ``. (The machine service's
        ``logs/ui_machine.log`` would only repeat its lines.)
        """
        return self._merged_tail(
            [*_linuxcnc_sources(), ("logs/ui_system.log (system service)", _UI_SYSTEM_LOG, _tag_ui_line)],
            lines,
        )

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    def _merged_tail(self, sources: List[_LogSource], lines: int) -> Dict[str, Any]:
        """The last ``lines`` lines of every source that exists (each
        through its tag function), under a header naming it; ``path``
        is the first source."""
        return _logs.merged_tail(sources, lines, reader=self._read_log_tail)

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    def status(self) -> Dict[str, Any]:
        ini = self.default_ini()
        name = self.default_machine()
        close_error_dialogs()
        pids = linuxcnc_pids()
        state: SessionState = self._transition or ("running" if pids else "stopped")
        if self._launcher_exited() and state in ("running", "stopping"):
            # The launcher is gone: the session is over (a failed start).
            state = "stopped"
        return {
            "state": state,
            "running": state != "stopped" and bool(pids),
            "owner": session_owner(pids),
            "running_ini": next(iter(running_inis(pids)), None),
            "pids": pids,
            # ``machine_name`` is kept as a deprecated alias of
            # ``default_machine`` so the existing generated API model
            # stays valid until the client is regenerated.
            "machine_name": name,
            "default_machine": name,
            "ini_path": str(ini) if ini else None,
            "ini_exists": ini is not None,
        }

    # ------------------------------------------------------------------ #
    # Start                                                               #
    # ------------------------------------------------------------------ #

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    def start(self, machine: Optional[str] = None) -> Dict[str, Any]:
        """Run ``linuxcnc <ini>`` as a console process (exclusive, see class doc)."""
        with self._exclusive("starting"):
            result = self._start(machine)
        # Re-read outside the transition so ``state`` is the settled one.
        return {**result, **self.status()}

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    def _start(self, machine: Optional[str] = None) -> Dict[str, Any]:
        """Run ``linuxcnc <ini>`` as a console process.

        Args:
            machine: Optional machine folder name under
                ``machine_config/machines``. When given, it is
                persisted as the default ("start implies main") and
                its ``config/machine.ini`` is launched. When omitted,
                the persisted default machine is started; a
                ``NotFoundError`` is raised when no default has been
                selected yet.
        """
        close_error_dialogs()
        running = linuxcnc_pids()
        if running and (self._launcher_exited() or self._orphaned_ui_session(running)):
            # What is left of a session whose launcher already exited (a
            # failed start winding down, or one that ended while this
            # service was restarting): clear it instead of "already running".
            logger.info("Clearing what is left of the last session (pids %s).", running)
            self._stop(_LEFTOVER_GRACE_SECONDS)
            running = linuxcnc_pids()
        if running:
            if session_owner(running) == "external":
                inis = running_inis(running)
                started_with = f" with {', '.join(inis)}" if inis else ""
                raise ConflictError(
                    f"Cannot start: LinuxCNC is already running from another process "
                    f"(pids {running}{started_with}). Terminate that LinuxCNC session first, "
                    f"then start the machine from this UI."
                )
            raise ConflictError(f"LinuxCNC is already running (pids {running}).")

        if machine is not None:
            # Starting a specific machine makes it the default — one
            # source of truth for "which machine is main".
            self.set_default_machine(machine)
        elif self.default_machine() is None:
            raise NotFoundError(
                "No default machine selected — select one with "
                "'Select as main' in the Machines explorer."
            )

        ini = self.machine_ini(self.default_machine())

        command = self._build_command(self._calibrated(ini))
        env = os.environ.copy()
        # LinuxCNC opens its GUI on the console display; a systemd
        # service has no DISPLAY of its own, so default to :0.
        env.setdefault("DISPLAY", ":0")
        # LinuxCNC also wants /sys/kernel/realtime, which not every
        # PREEMPT_RT kernel has, and else runs without realtime priority.
        if kernel_is_realtime():
            env.setdefault("LINUXCNC_FORCE_REALTIME", "1")
        # The G-code's M-code programs (M104, M106, M190 ...) call the
        # machine backend with it (core.machine_token).
        from core.machine_token import ENV as MACHINE_TOKEN_ENV, machine_token

        env[MACHINE_TOKEN_ENV] = machine_token()

        _CONSOLE_LOG.parent.mkdir(parents=True, exist_ok=True)
        _logs.rotate_if_large(_CONSOLE_LOG)
        try:
            log_handle = open(_CONSOLE_LOG, "a", buffering=1, encoding="utf-8")
        except OSError as exc:  # pragma: no cover - unwritable repo root
            raise BadRequestError(f"Cannot open console log {_CONSOLE_LOG}: {exc}") from exc

        # stdin: a pipe nothing is ever written to — NOT DEVNULL: with
        # DISPLAY = dummy LinuxCNC's display waits for ENTER ("press
        # <ENTER> to continue") and an EOF stdin shuts the whole session
        # down within a second. The session holds the write end itself
        # (``pass_fds``), not this service: when the UI service dies or
        # restarts mid-print, LinuxCNC must not see an EOF and stop.
        stdin_read, stdin_write = os.pipe()
        try:
            process = subprocess.Popen(
                command,
                # Relative INI references (e.g. HAL includes) resolve
                # against the machine's own config folder — the
                # deprecated active/ dir is no longer part of the
                # start path.
                stdin=stdin_read,
                pass_fds=(stdin_write,),
                # The UI raised its own OOM score; LinuxCNC gets the
                # old one back, so memory pressure kills the UI first.
                preexec_fn=_proc.restore_session_oom_score,
                cwd=str(ini.parent),
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                env=env,
                start_new_session=True,
            )
        except FileNotFoundError as exc:
            log_handle.close()
            raise NotFoundError(
                f"Cannot start LinuxCNC: {command[0]!r} executable not found."
            ) from exc
        except OSError as exc:
            log_handle.close()
            raise BadRequestError(f"Cannot start LinuxCNC: {exc}") from exc
        finally:
            os.close(stdin_read)
            os.close(stdin_write)

        self._process = process
        logger.info(
            "Started LinuxCNC session (pid %s): %s (console log: %s)",
            process.pid,
            " ".join(command),
            _CONSOLE_LOG,
        )
        # Reap the session when it ends (otherwise it lingers as a
        # zombie of this service) and release our copy of the log fd.
        threading.Thread(
            target=self._reap,
            args=(process, log_handle),
            name=f"linuxcnc-reaper-{process.pid}",
            daemon=True,
        ).start()

        # Give the launcher a beat so an immediate crash (missing INI
        # section, realtime error, …) surfaces as an error instead of
        # a phantom "running" status.
        time.sleep(0.5)
        if process.poll() is not None:
            tail = self._merged_tail(_linuxcnc_sources(), _CRASH_LOG_LINES)["log"]
            detail = f"LinuxCNC exited immediately (code {process.returncode})."
            if tail:
                detail += f"\n\n--- last {_CRASH_LOG_LINES} lines of {_CONSOLE_LOG.name} ---\n{tail}"
            else:
                detail += f" See {_CONSOLE_LOG} for the console output."
            raise BadRequestError(detail)

        status = self.status()
        status["started_pid"] = process.pid
        return status

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    @staticmethod
    def _calibrated(ini: Path) -> Path:
        """``machine.ini`` with ``calibration.ini``'s results merged in
        (``machine.calibrated.ini`` next to it), or ``ini`` itself. A broken
        calibration file never stops the machine: then the profile's values."""
        from core.bed_mesh_file import shift_active_mesh
        from core.calibration_file import CALIBRATED_INI_NAME, calibrated_ini, z_home_offset
        from domain_file_services import paths

        try:
            payload = json.loads((ini.parent / "hardware.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = {}
        payload_dict = payload if isinstance(payload, dict) else {}
        prev_ini = ini.parent / CALIBRATED_INI_NAME
        prev_z_home: Optional[float] = None
        try:
            prev_z_home = z_home_offset((prev_ini if prev_ini.exists() else ini).read_text(encoding="utf-8"),
                                        payload_dict)
        except OSError:
            prev_z_home = None
        try:
            path, keys = calibrated_ini(ini, payload_dict)
        except (OSError, ValueError, UnicodeError) as exc:
            logger.warning("calibration.ini not applied: %s", exc)
            return ini
        if keys:
            logger.info("Calibration overrides %s: %s", path.name, ", ".join(keys))
        if prev_z_home is not None and isinstance(payload_dict.get("z_virtual_endstop"), dict):
            mesh_cfg = payload_dict.get("bed_mesh")
            if isinstance(mesh_cfg, dict) and not mesh_cfg.get("zero_reference_position"):
                try:
                    new_z_home = z_home_offset(path.read_text(encoding="utf-8"), payload_dict)
                except OSError:
                    new_z_home = None
                if new_z_home is not None and abs(new_z_home - prev_z_home) > 1e-6:
                    delta = new_z_home - prev_z_home
                    if shift_active_mesh(paths.BED_MESHES_DIR, paths.ACTIVE_BED_MESH_FILE, delta):
                        logger.info("Calibration: shifted active bed mesh by %+.3f mm to match new Z HOME_OFFSET",
                                    delta)
        MachineLifecycleService._calibrate_boards(ini.parent)
        return path

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    @staticmethod
    def _calibrate_boards(config_dir: Path) -> None:
        """The StallGuard thresholds of calibration.ini into the board
        configs (synced to the boards' SD cards when LinuxCNC starts); the
        values loaded are noted for the Calibration tab."""
        from core.calibration_file import CalibrationFile, calibrate_board_configs, calibration_path

        store = CalibrationFile(calibration_path(config_dir))
        try:
            applied = calibrate_board_configs(config_dir, store.values())
            for joint, threshold in applied.items():
                store.set_state(f"sensorless_{joint}", loaded=threshold)
        except (OSError, ValueError) as exc:
            logger.warning("Board configs not calibrated: %s", exc)
            return
        if applied:
            logger.info("Calibration: StallGuard thresholds %s",
                        ", ".join(f"{j} {v}" for j, v in sorted(applied.items())))

    # @intent:INT-0008 Launch with linuxcnc -r and stdbuf so crash output reaches our log
    def _build_command(self, ini: Path) -> List[str]:
        """Resolve the launch command (``LINUXCNC_START_COMMAND`` override).

        The default command is ``linuxcnc -r <ini>``. Per ``linuxcnc(1)``,
        ``-r`` "disable[s] redirection of stdout and stderr to
        ``~/linuxcnc_print.txt`` and ``~/linuxcnc_debug.txt`` when
        stdin is not a tty" — which is exactly our case, since every
        session we spawn is detached. Without ``-r`` that redirect
        happens *inside* the child, downstream of our own
        ``stdout=log_handle`` on ``Popen``, so a crash's error text
        lands in those two home-directory files instead of
        ``_CONSOLE_LOG`` and our tee stays empty — LinuxCNC's on-screen
        error dialog still shows it (X11, not stdio), which is how
        the gap surfaces: visible on the machine's monitor, invisible
        to the UI. ``-r`` keeps everything flowing through the fds we
        actually captured. (``console_log()`` still also reads those
        two files as a fallback, for an ``LINUXCNC_START_COMMAND``
        override that omits ``-r``.)

        Also prefixed with ``stdbuf -oL -eL`` when available: with
        the redirect gone, LinuxCNC's plain-C-stdio output is now
        flowing into our file, but stdio still switches from
        line-buffered to fully block buffered once it's not a tty —
        so a hard abort (realtime error, segfault) can still lose
        whatever sat in that buffer unflushed. ``stdbuf`` forces line
        buffering regardless of the destination.
        """
        template = os.environ.get("LINUXCNC_START_COMMAND", "").strip()
        command = shlex.split(template.format(ini=str(ini))) if template else ["linuxcnc", "-r", str(ini)]
        if shutil.which("stdbuf"):
            command = ["stdbuf", "-oL", "-eL"] + command
        return command

    # ------------------------------------------------------------------ #
    # Stop                                                                #
    # ------------------------------------------------------------------ #

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    @staticmethod
    def _reap(process: "subprocess.Popen[bytes]", log_handle: IO[str]) -> None:
        try:
            code = process.wait()
            logger.info("LinuxCNC session (pid %s) exited with code %s.", process.pid, code)
        finally:
            log_handle.close()

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    def stop(self, grace_seconds: float = _STOP_GRACE_SECONDS) -> Dict[str, Any]:
        """Stop the running LinuxCNC session (exclusive, see class doc)."""
        with self._exclusive("stopping"):
            self._stop(grace_seconds)
        return self.status()

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    def _stop(self, grace_seconds: float = _STOP_GRACE_SECONDS) -> Dict[str, Any]:
        """Stop the running LinuxCNC session (SIGINT → SIGTERM → SIGKILL).

        Stops *any* session — also one started from another process with
        another INI (``owner == "external"``), which ``start()`` refuses
        to run alongside; this is how the operator clears it.
        """
        close_error_dialogs()
        pids = linuxcnc_pids()
        if not pids:
            return self.status()
        if session_owner(pids) == "external":
            logger.warning(
                "Stopping a LinuxCNC session started outside this UI (pids %s, INI %s).",
                pids,
                ", ".join(running_inis(pids)) or "unknown",
            )

        self._signal_all(pids, signal.SIGINT)
        if self._wait_for_exit(grace_seconds):
            logger.info("LinuxCNC stopped after SIGINT.")
            return self.status()

        pids = linuxcnc_pids()
        if pids and hasattr(signal, "SIGTERM"):
            self._signal_all(pids, signal.SIGTERM)
            if self._wait_for_exit(grace_seconds):
                logger.info("LinuxCNC stopped after SIGTERM.")
                return self.status()

        pids = linuxcnc_pids()
        if pids and hasattr(signal, "SIGKILL"):
            logger.warning("LinuxCNC did not exit — escalating to SIGKILL.")
            self._signal_all(pids, signal.SIGKILL)
            self._wait_for_exit(2.0)

        if linuxcnc_pids():
            raise ConflictError(
                f"LinuxCNC processes did not exit (pids {linuxcnc_pids()})."
            )
        return self.status()

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    def _signal_all(self, pids: List[int], sig: int) -> None:
        for pid in pids:
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                pass  # already gone
            except OSError as exc:
                logger.warning("signal %s to pid %s failed: %s", sig, pid, exc)

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    def _wait_for_exit(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not linuxcnc_pids():
                return True
            time.sleep(0.25)
        return not linuxcnc_pids()

    # ------------------------------------------------------------------ #
    # Upload to a Remora board                                            #
    # ------------------------------------------------------------------ #

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    def upload_to_board(self, file: Path) -> str:
        """Put ``config_<mcu>.txt`` / ``firmware.bin`` on its Remora board.

        Exclusive with start / stop / switch (a start must not grab the
        SPI link mid-upload), and refused while LinuxCNC runs — the
        driver owns the link then.
        """
        with self._exclusive("uploading"):
            if self.is_running():
                raise ConflictError("Stop LinuxCNC first — it owns the SPI link to the board.")
            return RemoraBoardUploader().upload(file)

    # ------------------------------------------------------------------ #
    # Switch machine                                                      #
    # ------------------------------------------------------------------ #

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    def switch(self, machine: Optional[str] = None, start_machine: bool = True) -> Dict[str, Any]:
        """Switch machines: stop → (select) → start.

        Args:
            machine: Optional path under ``machine_config/machines``
                to a generated machine (e.g. ``"PrintNC"`` or
                ``"PrintNC/configs"`` — both resolve to the same
                folder). Generate it first with ``POST
                /modules/machineconfig/machines/generate``. When
                given, it's persisted as the default machine (there
                is no separate deploy/copy step — ``start()`` already
                reads ``machines/<name>/config/machine.ini``
                directly); when omitted, the persisted default is
                simply restarted.
            start_machine: Start the new machine session after
                selecting it (default ``True``).
        """
        with self._exclusive("stopping"):
            if self.is_running():
                self._stop()

            if machine:
                self._select_generated_machine(machine)

            if not start_machine:
                result: Dict[str, Any] = {}
            else:
                # A fresh selection always means a fresh INI — drop the
                # cached service instances so ``start()`` sees the new file.
                from domain_file_services import reset_service_cache

                reset_service_cache()
                self._transition = "starting"
                result = self._start()
        return {**result, **self.status()}

    # @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
    def _select_generated_machine(self, machine: str) -> None:
        """Validate ``machine`` and persist it as the default.

        ``machine`` may be either a machine's own folder
        (``"PrintNC"``) or its ``configs/`` folder directly
        (``"PrintNC/configs"``) — :func:`resolve_machine_configs_dir`
        accepts both so callers don't need to know the generator's
        internal nesting convention. Either way, what gets persisted
        via :meth:`set_default_machine` is the plain path relative to
        ``machines/`` (the ``configs/`` suffix stripped), since that's
        what :meth:`machine_ini` expects.
        """
        from services.machinetemplates import resolve_machine_configs_dir

        machine_service = get_machine_service()
        try:
            configs_dir = resolve_machine_configs_dir(machine_service, machine)
        except ValueError as exc:
            raise BadRequestError(str(exc)) from exc
        if not configs_dir.exists() or not configs_dir.is_dir():
            raise NotFoundError(f"Machine not found: {machine}")

        relative_name = str(
            configs_dir.parent.relative_to(machine_service.root)
        ).replace("\\", "/")
        self.set_default_machine(relative_name)
        logger.info("Switched default machine to '%s'.", relative_name)


# Singleton provider
_SERVICE_INSTANCE: Optional[MachineLifecycleService] = None


# @intent:INT-0007 One lock for start/stop/switch; a second request gets 409
def get_machine_lifecycle_service() -> MachineLifecycleService:
    global _SERVICE_INSTANCE
    if _SERVICE_INSTANCE is None:
        _SERVICE_INSTANCE = MachineLifecycleService()
    return _SERVICE_INSTANCE
