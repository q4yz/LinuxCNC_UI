"""Tests for :class:`MachineLifecycleService` and its
``/api/v1/system/machine`` router.

The service shells out to ``pgrep``/``subprocess.Popen``/``os.kill``
to detect and control the real ``linuxcnc`` process — none of that
is available (or wanted) in CI, so every test here replaces those
three seams with dummies. No real LinuxCNC or hardware is needed,
matching the rest of the system service's test suite.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import services.MachineLifecycleService as mls_module
from exceptions import BadRequestError, ConflictError, NotFoundError
from services.MachineLifecycleService import MachineLifecycleService

# --------------------------------------------------------------------- #
# Fixtures                                                                #
# --------------------------------------------------------------------- #


@pytest.fixture()
def isolated_logs(monkeypatch, tmp_path):
    """Point every log source :class:`MachineLifecycleService` reads
    at an isolated tmp tree — otherwise ``console_log()`` would also
    pick up whatever real ``~/linuxcnc_print.txt`` /
    ``~/linuxcnc_debug.txt`` happen to exist in the test-running
    machine's actual home directory, making these tests non-hermetic.
    """
    console = tmp_path / "console.log"
    print_log = tmp_path / "linuxcnc_print.txt"
    debug_log = tmp_path / "linuxcnc_debug.txt"
    monkeypatch.setattr(mls_module, "_CONSOLE_LOG", console)
    monkeypatch.setattr(mls_module, "_HOME_PRINT_LOG", print_log)
    monkeypatch.setattr(mls_module, "_HOME_DEBUG_LOG", debug_log)
    ui_system = tmp_path / "ui_system.log"
    ui_machine = tmp_path / "ui_machine.log"  # never read: its lines are in LinuxCNC's logs
    monkeypatch.setattr(mls_module, "_UI_SYSTEM_LOG", ui_system)
    return {
        "console": console, "print": print_log, "debug": debug_log,
        "ui_system": ui_system, "ui_machine": ui_machine,
    }


@pytest.fixture()
def no_processes(monkeypatch):
    """Every ``pgrep`` probe misses — LinuxCNC is not running."""

    def fake_run(cmd, **kwargs):
        return SimpleNamespace(returncode=1, stdout="")

    monkeypatch.setattr(mls_module.subprocess, "run", fake_run)


@pytest.fixture()
def running_process(monkeypatch):
    """``pgrep -x 'linuxcnc|emc|…'`` reports pid 4242 (a live process)."""

    def fake_run(cmd, **kwargs):
        if cmd[:2] == ["pgrep", "-x"] and "linuxcnc" in cmd[2].split("|"):
            return SimpleNamespace(returncode=0, stdout="4242\n")
        return SimpleNamespace(returncode=1, stdout="")

    monkeypatch.setattr(mls_module.subprocess, "run", fake_run)


class _FakePopen:
    """Stand-in for ``subprocess.Popen`` — records the launch command
    and reports whatever exit state the test asks for."""

    last_command: list[str] | None = None

    def __init__(self, command, *, exit_code=None, pid=4242, **_kwargs):
        _FakePopen.last_command = command
        self.pid = pid
        self.returncode = exit_code
        self._exit_code = exit_code

    def poll(self):
        return self._exit_code

    def wait(self):
        """Reaper thread — a fake session "exits" at once."""
        return self._exit_code if self._exit_code is not None else 0


def _service() -> MachineLifecycleService:
    return MachineLifecycleService()


def _app() -> FastAPI:
    from routers.machine_lifecycle import router

    app = FastAPI()
    app.include_router(router)
    return app


def _client() -> TestClient:
    return TestClient(_app())


# --------------------------------------------------------------------- #
# Status / detection                                                     #
# --------------------------------------------------------------------- #


def test_status_reports_not_running(no_processes, isolated_machines_root):
    status = _service().status()
    assert status["running"] is False
    assert status["pids"] == []
    assert status["ini_exists"] is False
    assert status["ini_path"] is None


def test_status_reports_running_with_pids(running_process, isolated_machines_root):
    status = _service().status()
    assert status["running"] is True
    assert status["pids"] == [4242]


# --------------------------------------------------------------------- #
# Default machine (persisted selection)                                  #
# --------------------------------------------------------------------- #


@pytest.fixture()
def isolated_machines_root(monkeypatch, tmp_path, request):
    """Point ``MACHINE_CONFIG_DIR`` / ``MACHINES_DIR`` at an isolated
    tmp tree with a ``machines/`` folder.

    The default-machine helpers read ``MACHINE_CONFIG_DIR`` at call
    time (import inside the method), so patching the paths module is
    enough. The machine file service is a cached singleton, so the
    cache must be dropped both before and after.
    """
    from services import domain_file_services, reset_service_cache

    mc = tmp_path / "machine_config"
    machines = mc / "machines"
    machines.mkdir(parents=True)
    paths_mod = domain_file_services.paths
    monkeypatch.setattr(paths_mod, "MACHINE_CONFIG_DIR", mc)
    monkeypatch.setattr(paths_mod, "MACHINES_DIR", machines)
    reset_service_cache()
    request.addfinalizer(reset_service_cache)
    return {"machine_config": mc, "machines": machines}


def _make_machine(machines_root, name):
    """Create ``machines/<name>/config/machine.ini`` and return the ini."""
    cfg = machines_root / name / "config"
    cfg.mkdir(parents=True)
    ini = cfg / "machine.ini"
    ini.write_text("[EMC]\n")
    return ini


def test_default_machine_is_none_until_set(no_processes, isolated_machines_root):
    assert _service().default_machine() is None
    assert _service().default_ini() is None
    status = _service().status()
    assert status["default_machine"] is None
    assert status["ini_exists"] is False


def test_set_default_machine_persists_and_validates(no_processes, isolated_machines_root):
    ini = _make_machine(isolated_machines_root["machines"], "PrintNC")

    returned = _service().set_default_machine("PrintNC")

    assert returned == ini
    assert _service().default_machine() == "PrintNC"
    assert _service().default_ini() == ini
    # The selection survives on disk (a fresh service instance sees it).
    assert _service().default_machine() == "PrintNC"

    status = _service().status()
    assert status["default_machine"] == "PrintNC"
    # Deprecated alias kept in lockstep for the generated model.
    assert status["machine_name"] == "PrintNC"
    assert status["ini_path"] == str(ini)
    assert status["ini_exists"] is True


def test_machine_ini_accepts_the_generated_configs_layout(
    no_processes, isolated_machines_root, monkeypatch, tmp_path
):
    """Real generator output: ``machines/<name>/configs/machine.ini``
    (plural ``configs/``) must resolve even though the manual
    ``config/`` convention is tried first.
    """
    cfg = isolated_machines_root["machines"] / "printnc" / "configs"
    cfg.mkdir(parents=True)
    ini = cfg / "machine.ini"
    ini.write_text("[EMC]\n")

    assert _service().machine_ini("printnc") == ini

    _service().set_default_machine("printnc")
    assert _service().default_ini() == ini
    status = _service().status()
    assert status["default_machine"] == "printnc"
    assert status["ini_exists"] is True


def test_set_default_machine_rejects_missing_ini(no_processes, isolated_machines_root):
    (isolated_machines_root["machines"] / "Empty").mkdir()
    with pytest.raises(NotFoundError):
        _service().set_default_machine("Empty")
    assert _service().default_machine() is None


def test_machine_ini_rejects_path_escape(no_processes, isolated_machines_root):
    with pytest.raises(BadRequestError):
        _service().machine_ini("../outside")


# --------------------------------------------------------------------- #
# start()                                                                 #
# --------------------------------------------------------------------- #


def test_start_raises_conflict_when_already_running(running_process):
    with pytest.raises(ConflictError):
        _service().start()


def test_start_raises_not_found_without_default_machine(no_processes, isolated_machines_root):
    with pytest.raises(NotFoundError):
        _service().start()


def _patch_launch(monkeypatch, tmp_path, exit_code=None):
    """Replace the real process launch with ``_FakePopen``.

    ``shutil.which("stdbuf")`` is pinned to "not found" so the
    launch-command assertions below see the bare command — CI runs
    on ubuntu-latest, where the real ``stdbuf`` *is* on PATH, which
    would otherwise silently prepend ``["stdbuf", "-oL", "-eL"]`` and
    break every exact-match assertion here. The prefixing itself is
    covered separately in ``test_build_command_prefers_stdbuf_when_available``.
    """
    monkeypatch.setattr(mls_module, "_CONSOLE_LOG", tmp_path / "console.log")
    monkeypatch.setattr(mls_module, "_HOME_PRINT_LOG", tmp_path / "linuxcnc_print.txt")
    monkeypatch.setattr(mls_module, "_HOME_DEBUG_LOG", tmp_path / "linuxcnc_debug.txt")
    monkeypatch.setattr(mls_module.time, "sleep", lambda *_: None)
    monkeypatch.delenv("LINUXCNC_START_COMMAND", raising=False)
    monkeypatch.setattr(mls_module.shutil, "which", lambda name: None)
    monkeypatch.setattr(
        mls_module.subprocess,
        "Popen",
        lambda command, **kwargs: _FakePopen(command, exit_code=exit_code, pid=1234),
    )


def test_start_persists_and_launches_the_requested_machine(
    no_processes, isolated_machines_root, monkeypatch, tmp_path
):
    ini = _make_machine(isolated_machines_root["machines"], "PrintNC")
    _patch_launch(monkeypatch, tmp_path)

    result = _service().start(machine="PrintNC")

    # start implies main: the selection is persisted and the INI at
    # machines/<machine>/config/machine.ini is what gets launched.
    assert _service().default_machine() == "PrintNC"
    assert _FakePopen.last_command == ["linuxcnc", "-r", str(ini)]
    assert result["started_pid"] == 1234
    assert result["default_machine"] == "PrintNC"


def test_start_keeps_stdin_open_so_the_dummy_display_does_not_exit(
    no_processes, isolated_machines_root, monkeypatch, tmp_path
):
    # DISPLAY = dummy waits for ENTER on stdin; /dev/null (EOF) ended
    # every session ~1 s after start, so the machine stayed offline.
    _make_machine(isolated_machines_root["machines"], "PrintNC")
    _patch_launch(monkeypatch, tmp_path)
    seen: dict = {}
    monkeypatch.setattr(
        mls_module.subprocess,
        "Popen",
        lambda command, **kwargs: seen.update(kwargs) or _FakePopen(command, pid=1234),
    )

    _service().start(machine="PrintNC")

    # The session holds the pipe's write end itself, so the UI service
    # dying or restarting mid-print never hands LinuxCNC an EOF.
    stdin = seen["stdin"]
    assert isinstance(stdin, int) and stdin is not subprocess.PIPE
    (write_end,) = seen["pass_fds"]
    assert write_end != stdin
    assert seen["preexec_fn"] is mls_module._proc.restore_session_oom_score


def test_the_session_survives_the_service_closing_its_pipe_copies(tmp_path):
    # A real child with the start() wiring: after the parent dropped
    # both pipe ends (as start() does) the child reads no EOF.
    read_end, write_end = os.pipe()
    child = subprocess.Popen(
        [sys.executable, "-c",
         "import select,sys; r,_,_=select.select([sys.stdin],[],[],0.5); print('eof' if r else 'open')"],
        stdin=read_end,
        pass_fds=(write_end,),
        stdout=subprocess.PIPE,
        text=True,
    )
    os.close(read_end)
    os.close(write_end)
    out, _ = child.communicate(timeout=10)
    assert out.strip() == "open"


def test_start_clears_helpers_left_by_a_session_that_ended_during_a_restart(
    no_processes, isolated_machines_root, monkeypatch, tmp_path
):
    # The service restarted (no _process), the launcher is gone but
    # milltask lingers: that is no "already running" session.
    _make_machine(isolated_machines_root["machines"], "PrintNC")
    _patch_launch(monkeypatch, tmp_path)
    alive = {"pids": [555]}
    monkeypatch.setattr(mls_module, "linuxcnc_pids", lambda: list(alive["pids"]))
    monkeypatch.setattr(mls_module, "session_owner", lambda pids: "ui" if pids else None)
    monkeypatch.setattr(mls_module._proc, "process_name", lambda pid: "milltask")
    stopped = []

    def fake_stop(self, grace):
        stopped.append(grace)
        alive["pids"] = []
        return {}

    monkeypatch.setattr(mls_module.MachineLifecycleService, "_stop", fake_stop)

    result = _service().start(machine="PrintNC")

    assert stopped and result["started_pid"] == 1234


def test_start_still_refuses_a_live_session_after_a_restart(
    no_processes, isolated_machines_root, monkeypatch, tmp_path
):
    _make_machine(isolated_machines_root["machines"], "PrintNC")
    _patch_launch(monkeypatch, tmp_path)
    monkeypatch.setattr(mls_module, "linuxcnc_pids", lambda: [555, 556])
    monkeypatch.setattr(mls_module, "session_owner", lambda pids: "ui")
    names = {555: "linuxcnc", 556: "milltask"}
    monkeypatch.setattr(mls_module._proc, "process_name", names.__getitem__)

    with pytest.raises(mls_module.ConflictError):
        _service().start(machine="PrintNC")


def test_start_without_machine_launches_the_default(
    no_processes, isolated_machines_root, monkeypatch, tmp_path
):
    ini = _make_machine(isolated_machines_root["machines"], "OtherCNC")
    _service().set_default_machine("OtherCNC")
    _patch_launch(monkeypatch, tmp_path)

    result = _service().start()

    assert _FakePopen.last_command == ["linuxcnc", "-r", str(ini)]
    assert result["started_pid"] == 1234


def test_start_honours_command_override(
    no_processes, isolated_machines_root, monkeypatch, tmp_path
):
    ini = _make_machine(isolated_machines_root["machines"], "PrintNC")
    _service().set_default_machine("PrintNC")

    monkeypatch.setattr(mls_module, "_CONSOLE_LOG", tmp_path / "console.log")
    monkeypatch.setattr(mls_module.time, "sleep", lambda *_: None)
    monkeypatch.setenv("LINUXCNC_START_COMMAND", "xterm -e linuxcnc {ini}")
    monkeypatch.setattr(mls_module.shutil, "which", lambda name: None)
    monkeypatch.setattr(
        mls_module.subprocess,
        "Popen",
        lambda command, **kwargs: _FakePopen(command, exit_code=None, pid=1234),
    )

    _service().start()

    # Compare piecewise rather than the raw joined string: shlex.split
    # runs in POSIX mode regardless of host OS, so a Windows dev/test
    # machine's backslash path separators get eaten as escape
    # characters here — a test-environment quirk only, since the real
    # deployment target is always Linux (forward-slash paths).
    assert _FakePopen.last_command[:3] == ["xterm", "-e", "linuxcnc"]
    assert _FakePopen.last_command[3].replace("\\", "") == str(ini).replace("\\", "")


def test_build_command_prefers_stdbuf_when_available(monkeypatch):
    """LinuxCNC's own stdio is fully block-buffered once redirected
    to our log file, so a hard abort (realtime error, bad HAL/INI
    parse) can lose its entire error message — the operator still
    sees it in LinuxCNC's on-screen dialog (X11, not stdio) while the
    log stays empty. ``stdbuf -oL -eL`` forces line buffering so
    every line lands in the log as it's printed, crash or not."""
    ini = Path("PrintNC") / "config" / "machine.ini"
    monkeypatch.setattr(mls_module.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.delenv("LINUXCNC_START_COMMAND", raising=False)

    command = _service()._build_command(ini)

    assert command[:3] == ["stdbuf", "-oL", "-eL"]
    assert command[3:] == ["linuxcnc", "-r", str(ini)]


def test_build_command_skips_stdbuf_when_not_on_path(monkeypatch):
    """Also covers the default command shape: ``-r`` per linuxcnc(1)
    disables LinuxCNC's own redirect of stdout/stderr to
    ~/linuxcnc_print.txt / ~/linuxcnc_debug.txt (which fires whenever
    stdin isn't a tty — true for every detached session we spawn),
    so a crash's error text reaches our own tee instead of vanishing
    into those two files."""
    ini = Path("PrintNC") / "config" / "machine.ini"
    monkeypatch.setattr(mls_module.shutil, "which", lambda name: None)
    monkeypatch.delenv("LINUXCNC_START_COMMAND", raising=False)

    command = _service()._build_command(ini)

    assert command == ["linuxcnc", "-r", str(ini)]


def test_build_command_prefixes_stdbuf_before_an_override_too(monkeypatch):
    ini = Path("PrintNC") / "config" / "machine.ini"
    monkeypatch.setattr(mls_module.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setenv("LINUXCNC_START_COMMAND", "xterm -e linuxcnc {ini}")

    command = _service()._build_command(ini)

    # See test_start_honours_command_override: shlex.split runs in
    # POSIX mode regardless of host OS, so a Windows dev/test
    # machine's backslash path separators get eaten as escape
    # characters — a test-environment quirk only.
    assert command[:5] == ["stdbuf", "-oL", "-eL", "xterm", "-e"]
    assert command[5] == "linuxcnc"
    assert command[6].replace("\\", "") == str(ini).replace("\\", "")


def test_start_raises_bad_request_when_process_exits_immediately(
    no_processes, isolated_machines_root, monkeypatch, tmp_path
):
    _make_machine(isolated_machines_root["machines"], "PrintNC")
    _service().set_default_machine("PrintNC")
    _patch_launch(monkeypatch, tmp_path, exit_code=1)

    with pytest.raises(BadRequestError):
        _service().start()


def test_start_crash_error_includes_console_log_tail(
    no_processes, isolated_machines_root, monkeypatch, tmp_path
):
    """The immediate-crash error is the most common "why won't it
    start" case — the console log's tail rides along in the message
    so the UI shows the real problem without a follow-up request."""
    _make_machine(isolated_machines_root["machines"], "PrintNC")
    _service().set_default_machine("PrintNC")
    _patch_launch(monkeypatch, tmp_path, exit_code=1)

    console_log = tmp_path / "console.log"
    console_log.write_text("realtime delay error: max is 63684, expected < 1000\n", encoding="utf-8")

    with pytest.raises(BadRequestError) as excinfo:
        _service().start()

    assert "realtime delay error" in str(excinfo.value)


# --------------------------------------------------------------------- #
# console_log()                                                          #
# --------------------------------------------------------------------- #


def test_console_log_reports_missing_file(isolated_logs):
    result = _service().console_log()

    assert result["exists"] is False
    assert result["log"] == ""


def test_console_log_returns_the_requested_tail(isolated_logs):
    isolated_logs["console"].write_text(
        "\n".join(f"line {i}" for i in range(1, 11)) + "\n", encoding="utf-8"
    )

    result = _service().console_log(lines=3)

    assert result["exists"] is True
    assert result["path"] == str(isolated_logs["console"])
    assert "LinuxCNC: line 8\nLinuxCNC: line 9\nLinuxCNC: line 10" in result["log"]
    assert "logs/linuxcnc_console.log" in result["log"]


def test_console_log_merges_linuxcncs_own_redirect_targets(isolated_logs):
    """LinuxCNC redirects its own stdout/stderr to
    ``~/linuxcnc_print.txt`` / ``~/linuxcnc_debug.txt`` the moment it
    isn't talking to an interactive terminal — true for every
    detached session we spawn — so our tee alone can stay empty while
    the real crash text lands in one of these instead. Both must
    surface even when our own tee has nothing."""
    isolated_logs["debug"].write_text(
        "Error: INI file section [AXIS_0] missing required key STEPGEN_MAXVEL\n",
        encoding="utf-8",
    )

    result = _service().console_log()

    assert result["exists"] is True
    assert "STEPGEN_MAXVEL" in result["log"]
    assert "linuxcnc_debug.txt" in result["log"]


def test_console_log_labels_each_present_source(isolated_logs):
    isolated_logs["console"].write_text("tee output\n", encoding="utf-8")
    isolated_logs["print"].write_text("print output\n", encoding="utf-8")

    result = _service().console_log()

    assert "tee output" in result["log"]
    assert "print output" in result["log"]
    assert "linuxcnc_console.log" in result["log"]
    assert "linuxcnc_print.txt" in result["log"]
    # The debug log was never written — it must not appear as a
    # confusing empty section.
    assert "linuxcnc_debug.txt" not in result["log"]


def test_one_log_carries_linuxcnc_and_the_system_service(isolated_logs):
    """The system service runs outside LinuxCNC — its own log file is
    a section of the one log, every line tagged "UI: ". The machine
    service's file only repeats lines already in LinuxCNC's logs."""
    isolated_logs["console"].write_text("linuxcnc output\n", encoding="utf-8")
    isolated_logs["ui_system"].write_text("system service line\n\n", encoding="utf-8")
    isolated_logs["ui_machine"].write_text("machine service line\n", encoding="utf-8")

    log = _service().console_log()["log"]

    assert "LinuxCNC: linuxcnc output" in log
    assert "--- logs/ui_system.log (system service) ---\nUI: system service line\n" in log
    assert "machine service line" not in log


def test_the_crash_message_only_carries_linuxcncs_output(
    no_processes, isolated_machines_root, isolated_logs, monkeypatch, tmp_path
):
    _make_machine(isolated_machines_root["machines"], "PrintNC")
    _service().set_default_machine("PrintNC")
    _patch_launch(monkeypatch, tmp_path, exit_code=1)
    isolated_logs["console"].write_text("realtime delay error\n", encoding="utf-8")
    isolated_logs["ui_system"].write_text("system service line\n", encoding="utf-8")

    with pytest.raises(BadRequestError) as excinfo:
        _service().start()

    assert "realtime delay error" in str(excinfo.value)
    assert "system service line" not in str(excinfo.value)


def test_linuxcnc_log_tags_each_line_by_source(isolated_logs):
    """The machine backend runs inside LinuxCNC (loadusr), so its
    lines — tagged "UI: " at the source — share LinuxCNC's log; every
    other line is tagged "LinuxCNC: " so the log can be filtered."""
    isolated_logs["print"].write_text(
        "Starting LinuxCNC...\nUI: INFO:backend.machine.main:webgui ready\n\nhalcmd: ok\n",
        encoding="utf-8",
    )

    lines = _service().console_log()["log"].splitlines()[1:]  # after the section header

    assert lines == [
        "LinuxCNC: Starting LinuxCNC...",
        "UI: INFO:backend.machine.main:webgui ready",
        "",
        "LinuxCNC: halcmd: ok",
    ]




# --------------------------------------------------------------------- #
# stop()                                                                  #
# --------------------------------------------------------------------- #


def test_stop_is_a_noop_when_nothing_running(no_processes, monkeypatch):
    calls = []
    monkeypatch.setattr(mls_module.os, "kill", lambda *a: calls.append(a))

    result = _service().stop()

    assert result["running"] is False
    assert calls == []


def test_stop_sends_sigint_and_succeeds(monkeypatch):
    state = {"alive": True}

    def fake_run(cmd, **kwargs):
        if state["alive"] and cmd[:2] == ["pgrep", "-x"] and "linuxcnc" in cmd[2].split("|"):
            return SimpleNamespace(returncode=0, stdout="4242\n")
        return SimpleNamespace(returncode=1, stdout="")

    killed = []

    def fake_kill(pid, sig):
        killed.append((pid, sig))
        if sig == signal.SIGINT:
            state["alive"] = False

    monkeypatch.setattr(mls_module.subprocess, "run", fake_run)
    monkeypatch.setattr(mls_module.os, "kill", fake_kill)

    result = _service().stop()

    assert killed == [(4242, signal.SIGINT)]
    assert result["running"] is False


@pytest.mark.skipif(not hasattr(signal, "SIGKILL"), reason="SIGKILL is POSIX-only; the deploy target is always Linux")
def test_stop_escalates_to_sigterm_then_sigkill(monkeypatch):
    # Ignores SIGINT and SIGTERM, only "dies" on SIGKILL.
    state = {"alive": True}

    def fake_run(cmd, **kwargs):
        if state["alive"] and cmd[:2] == ["pgrep", "-x"] and "linuxcnc" in cmd[2].split("|"):
            return SimpleNamespace(returncode=0, stdout="4242\n")
        return SimpleNamespace(returncode=1, stdout="")

    killed = []

    def fake_kill(pid, sig):
        killed.append((pid, sig))
        if sig == signal.SIGKILL:
            state["alive"] = False

    monkeypatch.setattr(mls_module.subprocess, "run", fake_run)
    monkeypatch.setattr(mls_module.os, "kill", fake_kill)
    monkeypatch.setattr(mls_module.time, "sleep", lambda *_: None)
    monkeypatch.setattr(mls_module, "_STOP_GRACE_SECONDS", 0.0)

    result = _service().stop(grace_seconds=0.0)

    assert [sig for _, sig in killed] == [signal.SIGINT, signal.SIGTERM, signal.SIGKILL]
    assert result["running"] is False


# --------------------------------------------------------------------- #
# switch()                                                                #
# --------------------------------------------------------------------- #


def _isolated_machine_dirs(monkeypatch, tmp_path, request):
    from services import domain_file_services, reset_service_cache

    mc = tmp_path / "machine_config"
    profiles = mc / "profiles"
    machines = mc / "machines"
    for d in (profiles, machines):
        d.mkdir(parents=True, exist_ok=True)

    paths_mod = domain_file_services.paths
    monkeypatch.setattr(paths_mod, "MACHINE_CONFIG_DIR", mc)
    monkeypatch.setattr(paths_mod, "PROFILES_DIR", profiles)
    monkeypatch.setattr(paths_mod, "MACHINES_DIR", machines)
    reset_service_cache()
    # The cached MachineFileService singleton outlives monkeypatch's
    # own teardown (which only reverts the setattr calls above, not
    # the cache built from them) — without dropping it here too, the
    # next test to call get_machine_service() inherits this test's
    # (by then deleted) tmp path instead of a fresh, correctly-pointed
    # instance.
    request.addfinalizer(reset_service_cache)
    return {"machine_config": mc, "profiles": profiles, "machines": machines}


def test_switch_raises_not_found_for_unknown_machine(no_processes, monkeypatch, tmp_path, request):
    _isolated_machine_dirs(monkeypatch, tmp_path, request)

    with pytest.raises(NotFoundError):
        _service().switch(machine="no-such-machine", start_machine=False)


def test_switch_without_a_machine_just_returns_status(no_processes, monkeypatch, tmp_path, request):
    """Omitting ``machine`` restarts whatever is already the persisted
    default — no selection step, so it never raises even with no
    default machine set yet (``start_machine=False`` short-circuits
    before ``start()`` would raise ``NotFoundError``)."""
    _isolated_machine_dirs(monkeypatch, tmp_path, request)

    result = _service().switch(machine=None, start_machine=False)
    assert result["running"] is False


def test_switch_selects_generated_machine_then_reports_status(no_processes, monkeypatch, tmp_path, request):
    dirs = _isolated_machine_dirs(monkeypatch, tmp_path, request)
    machine_dir = dirs["machines"] / "PrintNC" / "configs"
    machine_dir.mkdir(parents=True)
    (machine_dir / "machine.ini").write_text("[EMC]\nMACHINE = PrintNC\n")

    result = _service().switch(machine="PrintNC", start_machine=False)

    # No copy step — switch() just persists "PrintNC" as the default
    # machine (start() already reads machines/<name>/ directly), so
    # status() reports it immediately.
    assert result["default_machine"] == "PrintNC"
    assert result["ini_exists"] is True
    assert _service().default_machine() == "PrintNC"


# --------------------------------------------------------------------- #
# Router (HTTP layer)                                                     #
# --------------------------------------------------------------------- #


def test_get_status_endpoint_returns_200(no_processes, isolated_machines_root):
    response = _client().get("/api/v1/system/machine")
    assert response.status_code == 200
    body = response.json()
    assert body == {
        "state": "stopped",
        "running": False,
        "owner": None,
        "running_ini": None,
        "pids": [],
        "machine_name": None,
        "default_machine": None,
        "ini_path": None,
        "ini_exists": False,
    }


def test_start_endpoint_returns_404_without_default_machine(no_processes, isolated_machines_root):
    response = _client().post("/api/v1/system/machine/start")
    assert response.status_code == 404


def test_start_endpoint_returns_409_when_already_running(running_process):
    response = _client().post("/api/v1/system/machine/start")
    assert response.status_code == 409


def test_start_endpoint_with_machine_body_persists_default(
    no_processes, isolated_machines_root, monkeypatch, tmp_path
):
    ini = _make_machine(isolated_machines_root["machines"], "PrintNC")
    _patch_launch(monkeypatch, tmp_path)

    response = _client().post(
        "/api/v1/system/machine/start",
        json={"machine": "PrintNC"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["started_pid"] == 1234
    assert body["default_machine"] == "PrintNC"
    assert body["ini_path"] == str(ini)
    assert _service().default_machine() == "PrintNC"


def test_set_default_endpoint_persists_without_starting(
    no_processes, isolated_machines_root
):
    _make_machine(isolated_machines_root["machines"], "PrintNC")

    response = _client().post(
        "/api/v1/system/machine/default",
        json={"machine": "PrintNC"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["default_machine"] == "PrintNC"
    assert body["running"] is False
    # Selection persisted, nothing launched.
    assert _service().default_machine() == "PrintNC"


def test_set_default_endpoint_returns_404_for_missing_ini(
    no_processes, isolated_machines_root
):
    (isolated_machines_root["machines"] / "Empty").mkdir()
    response = _client().post(
        "/api/v1/system/machine/default",
        json={"machine": "Empty"},
    )
    assert response.status_code == 404


def test_stop_endpoint_returns_200_when_already_stopped(no_processes, isolated_machines_root):
    response = _client().post("/api/v1/system/machine/stop")
    assert response.status_code == 200
    assert response.json()["running"] is False


def test_log_endpoint_returns_the_tail(isolated_logs):
    isolated_logs["console"].write_text("boom: config error\n", encoding="utf-8")

    response = _client().get("/api/v1/system/machine/log")

    assert response.status_code == 200
    body = response.json()
    assert body["exists"] is True
    assert "boom: config error" in body["log"]


def test_log_endpoint_reports_missing_file(isolated_logs):
    response = _client().get("/api/v1/system/machine/log")

    assert response.status_code == 200
    body = response.json()
    assert body["exists"] is False
    assert body["log"] == ""


# --------------------------------------------------------------------- #
# Robustness: zombies, concurrent transitions, reaping                    #
# --------------------------------------------------------------------- #


def test_zombie_session_is_not_reported_as_running(running_process, monkeypatch):
    """An exited-but-unreaped ``linuxcnc`` is still listed by pgrep; it
    must not keep the UI in "running" (nor make stop() SIGKILL a ghost)."""
    monkeypatch.setattr(mls_module, "_is_zombie", lambda pid: True)
    assert mls_module.linuxcnc_pids() == []
    assert _service().status()["state"] == "stopped"


def test_is_zombie_reads_the_proc_state_after_the_last_paren(monkeypatch):
    stats = {
        "/proc/1/stat": "1 (linuxcnc) Z 0 1 1 0",
        "/proc/2/stat": "2 (weird) name)) S 0 2 2 0",
    }

    def fake_read_text(self, *args, **kwargs):
        key = str(self).replace("\\", "/")
        if key not in stats:
            raise FileNotFoundError(key)
        return stats[key]

    monkeypatch.setattr(mls_module.Path, "read_text", fake_read_text)
    assert mls_module._is_zombie(1) is True
    assert mls_module._is_zombie(2) is False
    assert mls_module._is_zombie(3) is False  # no /proc entry -> not a zombie


def test_one_pgrep_call_covers_every_session_process(monkeypatch):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(returncode=1, stdout="")

    monkeypatch.setattr(mls_module.subprocess, "run", fake_run)
    mls_module.linuxcnc_pids()
    assert calls == [["pgrep", "-x", "linuxcnc|emc|milltask|linuxcncsvr"]]


def test_a_second_transition_while_one_runs_is_a_conflict(no_processes, monkeypatch):
    """Two clicks / two browsers: the second start must not launch a
    second session; status reports what is going on. (A start waits for
    a running stop first — briefly here — and is refused only after.)"""
    monkeypatch.setattr(mls_module, "_START_WAITS_FOR_STOP_SECONDS", 0.1)
    service = _service()
    with service._exclusive("stopping"):
        assert service.status()["state"] == "stopping"
        with pytest.raises(ConflictError) as exc_info:
            service.start()
        assert "stopping" in str(exc_info.value.detail)
        with pytest.raises(ConflictError):
            service.stop()
    # Released again afterwards.
    assert service.status()["state"] == "stopped"
    assert service.stop()["state"] == "stopped"


def test_started_session_is_reaped_and_its_log_closed(
    no_processes, isolated_machines_root, monkeypatch, tmp_path
):
    """The system service is the session's parent: it must wait() for it
    (no zombie) and release its copy of the console-log fd."""
    _make_machine(isolated_machines_root["machines"], "PrintNC")
    _patch_launch(monkeypatch, tmp_path)

    reaped = []
    real_reap = MachineLifecycleService._reap

    def recording_reap(process, log_handle):
        real_reap(process, log_handle)
        reaped.append(log_handle.closed)

    monkeypatch.setattr(MachineLifecycleService, "_reap", staticmethod(recording_reap))
    threads = []
    real_thread = mls_module.threading.Thread

    def capture_thread(*args, **kwargs):
        thread = real_thread(*args, **kwargs)
        threads.append(thread)
        return thread

    monkeypatch.setattr(mls_module.threading, "Thread", capture_thread)

    _service().start(machine="PrintNC")
    for thread in threads:
        thread.join(timeout=5)
    assert reaped == [True]


# --------------------------------------------------------------------- #
# LinuxCNC started outside this UI                                        #
# --------------------------------------------------------------------- #


def _fake_cmdlines(monkeypatch, cmdlines):
    monkeypatch.setattr(mls_module, "_cmdline", lambda pid: cmdlines.get(pid, []))


def test_session_with_a_ui_machine_ini_is_owned_by_the_ui(isolated_machines_root, monkeypatch):
    ini = _make_machine(isolated_machines_root["machines"], "PrintNC")
    _fake_cmdlines(monkeypatch, {
        10: ["/bin/sh", "/usr/bin/linuxcnc", "-r", str(ini)],
        11: ["milltask", "-ini", str(ini)],
    })
    assert mls_module.session_owner([10, 11]) == "ui"
    assert mls_module.running_inis([10, 11]) == [str(ini)]


def test_session_with_a_foreign_ini_is_external(isolated_machines_root, monkeypatch):
    _fake_cmdlines(monkeypatch, {10: ["/bin/sh", "/usr/bin/linuxcnc", "/home/cnc/configs/sim/axis.ini"]})
    assert mls_module.session_owner([10]) == "external"


def test_session_whose_ini_cannot_be_read_is_external(monkeypatch):
    _fake_cmdlines(monkeypatch, {})
    assert mls_module.session_owner([10]) == "external"
    assert mls_module.session_owner([]) is None


def test_start_refuses_with_a_clear_error_while_an_external_session_runs(
    running_process, isolated_machines_root, monkeypatch
):
    _make_machine(isolated_machines_root["machines"], "PrintNC")
    _fake_cmdlines(monkeypatch, {4242: ["/bin/sh", "/usr/bin/linuxcnc", "/home/cnc/sim/axis.ini"]})

    with pytest.raises(ConflictError) as exc_info:
        _service().start(machine="PrintNC")
    detail = str(exc_info.value.detail)
    assert "another process" in detail
    assert "/home/cnc/sim/axis.ini" in detail
    assert "Terminate" in detail

    status = _service().status()
    assert (status["state"], status["owner"]) == ("running", "external")
    assert status["running_ini"] == "/home/cnc/sim/axis.ini"


def test_start_endpoint_returns_the_external_session_error(running_process, monkeypatch):
    _fake_cmdlines(monkeypatch, {4242: ["linuxcnc", "/opt/other/machine.ini"]})
    response = _client().post("/api/v1/system/machine/start")
    assert response.status_code == 409
    assert "another process" in response.json()["detail"]


def test_stop_also_stops_a_session_started_from_another_process(monkeypatch):
    """Stop works on any session — it is how an external one is cleared
    before starting the machine from this UI."""
    state = {"alive": True}

    def fake_run(cmd, **kwargs):
        if state["alive"] and cmd[:2] == ["pgrep", "-x"]:
            return SimpleNamespace(returncode=0, stdout="4242\n")
        return SimpleNamespace(returncode=1, stdout="")

    killed = []

    def fake_kill(pid, sig):
        killed.append((pid, sig))
        state["alive"] = False

    monkeypatch.setattr(mls_module.subprocess, "run", fake_run)
    monkeypatch.setattr(mls_module.os, "kill", fake_kill)
    _fake_cmdlines(monkeypatch, {4242: ["/bin/sh", "/usr/bin/linuxcnc", "/home/cnc/sim/axis.ini"]})

    result = _service().stop()
    assert killed == [(4242, signal.SIGINT)]
    assert result["state"] == "stopped"


# --------------------------------------------------------------------- #
# A failed start: the launcher waits on LinuxCNC's error dialog           #
# --------------------------------------------------------------------- #


def _failed_session(monkeypatch):
    """The launcher (4242) lives while its error dialog (5151) is open."""
    state = {"dialog": True}

    def fake_run(cmd, **kwargs):
        if cmd[:2] == ["pgrep", "-f"] and cmd[2] == "show_errors.tcl" and state["dialog"]:
            return SimpleNamespace(returncode=0, stdout="5151\n")
        if state["dialog"] and cmd[:2] == ["pgrep", "-x"] and "linuxcnc" in cmd[2].split("|"):
            return SimpleNamespace(returncode=0, stdout="4242\n")
        return SimpleNamespace(returncode=1, stdout="")

    killed = []

    def fake_kill(pid, sig):
        killed.append((pid, sig))
        if pid == 5151:
            state["dialog"] = False   # closing the dialog ends the launcher

    monkeypatch.setattr(mls_module.subprocess, "run", fake_run)
    monkeypatch.setattr(mls_module.os, "kill", fake_kill)
    monkeypatch.setattr(mls_module.time, "sleep", lambda *_: None)
    return killed


def test_status_closes_the_error_dialog_of_a_failed_start(monkeypatch):
    killed = _failed_session(monkeypatch)

    status = _service().status()

    assert killed == [(5151, signal.SIGTERM)]
    assert status["running"] is False and status["state"] == "stopped"


def test_stop_of_a_failed_start_needs_no_sigkill(monkeypatch):
    killed = _failed_session(monkeypatch)

    result = _service().stop()

    assert killed == [(5151, signal.SIGTERM)]
    assert result["running"] is False


# --------------------------------------------------------------------- #
# A failed start winding down (board report: "stopping — try again")     #
# --------------------------------------------------------------------- #


def test_status_is_stopped_once_the_launcher_exited(running_process):
    """Helper processes may linger after the launcher exited; the session is over."""
    service = _service()
    service._process = SimpleNamespace(poll=lambda: 1)
    status = service.status()
    assert status["state"] == "stopped" and status["running"] is False
    service._process = SimpleNamespace(poll=lambda: None)
    assert service.status()["state"] == "running"


def test_start_clears_the_leftovers_of_an_exited_launcher(running_process, monkeypatch):
    service = _service()
    service._process = SimpleNamespace(poll=lambda: 1)
    stopped = []
    monkeypatch.setattr(service, "_stop", lambda grace: stopped.append(grace))
    # Still "running" after the clean-up: refused, but only after trying.
    with pytest.raises(ConflictError):
        service._start()
    assert stopped == [mls_module._LEFTOVER_GRACE_SECONDS]


def test_a_start_waits_for_a_running_stop(no_processes, monkeypatch):
    import threading

    service = _service()
    service._lock.acquire()
    service._transition = "stopping"
    monkeypatch.setattr(mls_module, "_START_WAITS_FOR_STOP_SECONDS", 2.0)
    threading.Timer(0.2, lambda: (setattr(service, "_transition", None), service._lock.release())).start()
    with service._exclusive("starting"):
        assert service._transition == "starting"


def test_a_start_during_a_start_is_still_refused(no_processes):
    service = _service()
    service._lock.acquire()
    service._transition = "starting"
    with pytest.raises(ConflictError):
        with service._exclusive("starting"):
            pass


def test_the_ui_raises_its_oom_score_and_linuxcnc_gets_the_old_one(tmp_path, monkeypatch):
    from services import linuxcnc_process as proc

    score = tmp_path / "oom_score_adj"
    score.write_text("0\n")
    monkeypatch.setattr(proc, "_SESSION_OOM_SCORE_ADJ", None)
    monkeypatch.setattr(proc, "OOM_SCORE_ADJ", score)

    assert proc.deprioritise_ui_for_oom(500) is True
    assert score.read_text().strip() == "500"
    # The forked launcher writes the old value back.
    proc.restore_session_oom_score()
    # procfs takes the value from offset 0; a plain file keeps the tail.
    assert score.read_text().startswith("0")
    # Already high enough: left alone.
    score.write_text("800\n")
    assert proc.deprioritise_ui_for_oom(500) is False


def test_launcher_running_needs_the_linuxcnc_launcher():
    from services.linuxcnc_process import launcher_running

    names = {1: "milltask", 2: "linuxcncsvr", 3: "linuxcnc", 4: ""}
    assert launcher_running([1, 2], read_name=names.__getitem__) is False
    assert launcher_running([1, 3], read_name=names.__getitem__) is True
    # An unreadable name never counts as "gone".
    assert launcher_running([1, 4], read_name=names.__getitem__) is True


def test_the_console_log_is_rotated_once_it_is_large(tmp_path):
    from services.lifecycle_logs import rotate_if_large

    log = tmp_path / "linuxcnc_console.log"
    log.write_text("x" * 10)
    assert rotate_if_large(log, max_bytes=100) is False
    log.write_text("a" * 200)
    assert rotate_if_large(log, max_bytes=100, backups=2) is True
    log.write_text("b" * 200)
    assert rotate_if_large(log, max_bytes=100, backups=2) is True
    assert not log.exists()
    assert (tmp_path / "linuxcnc_console.log.1").read_text().startswith("b")
    assert (tmp_path / "linuxcnc_console.log.2").read_text().startswith("a")
    assert rotate_if_large(tmp_path / "missing.log") is False


@pytest.mark.parametrize(("version", "own", "expected"), [
    ("#1 SMP PREEMPT_RT Debian 6.12", None, "1"),
    ("#1 SMP PREEMPT Debian 6.12", None, None),
    ("#1 SMP PREEMPT_RT Debian 6.12", "0", "0"),
])
def test_start_forces_realtime_only_on_a_realtime_kernel(
    no_processes, isolated_machines_root, monkeypatch, tmp_path, version, own, expected
):
    _make_machine(isolated_machines_root["machines"], "PrintNC")
    _patch_launch(monkeypatch, tmp_path)
    monkeypatch.setattr(mls_module.os, "uname", lambda: SimpleNamespace(version=version))
    monkeypatch.delenv("LINUXCNC_FORCE_REALTIME", raising=False)
    if own is not None:
        monkeypatch.setenv("LINUXCNC_FORCE_REALTIME", own)
    seen: dict = {}
    monkeypatch.setattr(
        mls_module.subprocess,
        "Popen",
        lambda command, **kwargs: seen.update(kwargs) or _FakePopen(command, pid=1234),
    )
    _service().start(machine="PrintNC")
    assert seen["env"].get("LINUXCNC_FORCE_REALTIME") == expected
