"""TestClient-free unit tests for the MachineLifecycleService split:
- services.linuxcnc_process
- services.lifecycle_logs
- services.MachineLifecycleService facade exports & monkeypatch hooks
"""
from __future__ import annotations

import signal
import subprocess
from pathlib import Path
from types import SimpleNamespace

from services import MachineLifecycleService as mls_module
from services import lifecycle_logs, linuxcnc_process


# --------------------------------------------------------------------------- #
# 1. Direct unit tests for linuxcnc_process                                   #
# --------------------------------------------------------------------------- #


def test_is_zombie_parses_proc_stat(monkeypatch):
    def fake_read_text(self, *args, **kwargs):
        if str(self) == "/proc/101/stat":
            return "101 (linuxcnc (sh)) Z 1 1 1 0"
        if str(self) == "/proc/102/stat":
            return "102 (linuxcnc) S 1 1 1 0"
        raise OSError("no such proc")

    monkeypatch.setattr(Path, "read_text", fake_read_text)
    assert linuxcnc_process.is_zombie(101) is True
    assert linuxcnc_process.is_zombie(102) is False
    assert linuxcnc_process.is_zombie(999) is False


def test_cmdline_and_running_inis():
    fake_cmds = {
        10: ["linuxcnc", "-r", "/machines/m1/config/machine.ini"],
        11: ["milltask", "-ini", "/machines/m1/config/machine.ini"],
        12: ["linuxcncsvr", "-ini", "/other/foo.INI"],
    }
    inis = linuxcnc_process.running_inis([10, 11, 12], read_cmdline=lambda p: fake_cmds[p])
    assert inis == ["/machines/m1/config/machine.ini", "/other/foo.INI"]


def test_session_owner_classification():
    assert linuxcnc_process.session_owner([]) is None
    assert (
        linuxcnc_process.session_owner(
            [1],
            get_running_inis=lambda _p: ["/ui/machines/a/config/machine.ini"],
            check_ui_ini=lambda p: p.startswith("/ui/"),
        )
        == "ui"
    )
    assert (
        linuxcnc_process.session_owner(
            [1],
            get_running_inis=lambda _p: ["/external/sim.ini"],
            check_ui_ini=lambda p: p.startswith("/ui/"),
        )
        == "external"
    )
    assert (
        linuxcnc_process.session_owner(
            [1],
            get_running_inis=lambda _p: [],
            check_ui_ini=lambda _p: True,
        )
        == "external"
    )


def test_linuxcnc_pids_and_error_dialog_pids_via_subprocess(monkeypatch):
    def fake_run(cmd, **_kwargs):
        if cmd[1] == "-x":
            return SimpleNamespace(returncode=0, stdout="42\n7\n99\n")
        return SimpleNamespace(returncode=0, stdout="500\n")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert linuxcnc_process.linuxcnc_pids(check_zombie=lambda pid: pid == 99) == [7, 42]
    assert linuxcnc_process.error_dialog_pids() == [500]


def test_close_error_dialogs_sends_sigterm_and_waits(monkeypatch):
    killed = []
    sleeps = []
    calls = iter([[10], []])

    monkeypatch.setattr(linuxcnc_process.os, "kill", lambda pid, sig: killed.append((pid, sig)))
    monkeypatch.setattr(linuxcnc_process.time, "sleep", lambda dt: sleeps.append(dt))

    closed = linuxcnc_process.close_error_dialogs(
        get_dialog_pids=lambda: [777],
        get_linuxcnc_pids=lambda: next(calls, []),
        console_log=Path("/tmp/console.log"),
    )
    assert closed is True
    assert killed == [(777, signal.SIGTERM)]
    assert len(sleeps) == 1


# --------------------------------------------------------------------------- #
# 2. Direct unit tests for lifecycle_logs                                     #
# --------------------------------------------------------------------------- #


def test_tag_helpers():
    assert lifecycle_logs.tag_linuxcnc_line("hello") == "LinuxCNC: hello"
    assert lifecycle_logs.tag_linuxcnc_line("UI: already tagged") == "UI: already tagged"
    assert lifecycle_logs.tag_linuxcnc_line("   ") == "   "
    assert lifecycle_logs.tag_ui_line("boot") == "UI: boot"
    assert lifecycle_logs.tag_ui_line("") == ""


def test_read_log_tail_respects_max_bytes_and_missing(tmp_path):
    missing = tmp_path / "missing.log"
    assert lifecycle_logs.read_log_tail(missing) is None

    log_file = tmp_path / "big.log"
    log_file.write_text("0123456789abcdef", encoding="utf-8")
    assert lifecycle_logs.read_log_tail(log_file, max_bytes=6) == "abcdef"


def test_merged_tail_combines_present_and_empty_sources(tmp_path):
    first = tmp_path / "a.log"
    second = tmp_path / "b.log"
    missing = tmp_path / "c.log"
    first.write_text("line1\nline2\nline3\n", encoding="utf-8")
    second.write_text("", encoding="utf-8")

    result = lifecycle_logs.merged_tail(
        [
            ("first", first, lifecycle_logs.tag_linuxcnc_line),
            ("second", second, lifecycle_logs.tag_ui_line),
            ("missing", missing, lifecycle_logs.tag_ui_line),
        ],
        lines=2,
    )
    assert result["path"] == str(first)
    assert result["exists"] is True
    assert "--- first ---\nLinuxCNC: line2\nLinuxCNC: line3" in result["log"]
    assert "--- second ---\n(empty)" in result["log"]
    assert "missing" not in result["log"]


# --------------------------------------------------------------------------- #
# 3. MachineLifecycleService facade monkeypatch compatibility                 #
# --------------------------------------------------------------------------- #


def test_facade_monkeypatch_is_zombie_and_subprocess_run(monkeypatch):
    monkeypatch.setattr(
        mls_module.subprocess,
        "run",
        lambda cmd, **_kw: SimpleNamespace(returncode=0, stdout="10\n20\n"),
    )
    monkeypatch.setattr(mls_module, "_is_zombie", lambda pid: pid == 20)
    assert mls_module.linuxcnc_pids() == [10]


def test_facade_monkeypatch_cmdline_affects_running_inis_and_session_owner(monkeypatch, tmp_path):
    import domain_file_services.paths as paths_mod

    monkeypatch.setattr(paths_mod, "MACHINES_DIR", tmp_path)
    ui_ini = tmp_path / "printer" / "config" / "machine.ini"
    monkeypatch.setattr(mls_module, "_cmdline", lambda pid: ["linuxcnc", "-r", str(ui_ini)])

    assert mls_module.running_inis([123]) == [str(ui_ini)]
    assert mls_module.session_owner([123]) == "ui"


def test_facade_monkeypatch_log_globals_and_console_log(monkeypatch, tmp_path):
    console = tmp_path / "console.log"
    print_log = tmp_path / "print.txt"
    debug_log = tmp_path / "debug.txt"
    ui_log = tmp_path / "ui.log"
    console.write_text("hal loaded\n", encoding="utf-8")
    ui_log.write_text("service started\n", encoding="utf-8")

    monkeypatch.setattr(mls_module, "_CONSOLE_LOG", console)
    monkeypatch.setattr(mls_module, "_HOME_PRINT_LOG", print_log)
    monkeypatch.setattr(mls_module, "_HOME_DEBUG_LOG", debug_log)
    monkeypatch.setattr(mls_module, "_UI_SYSTEM_LOG", ui_log)

    svc = mls_module.MachineLifecycleService()
    out = svc.console_log(lines=10)
    assert out["path"] == str(console)
    assert out["exists"] is True
    assert "LinuxCNC: hal loaded" in out["log"]
    assert "UI: service started" in out["log"]


def test_facade_monkeypatch_close_error_dialogs_uses_facade_linuxcnc_pids_and_os_kill(monkeypatch):
    killed = []
    sleeps = []
    monkeypatch.setattr(mls_module, "error_dialog_pids", lambda: [888])
    calls = iter([[1], []])
    monkeypatch.setattr(mls_module, "linuxcnc_pids", lambda: next(calls, []))
    monkeypatch.setattr(mls_module.os, "kill", lambda pid, sig: killed.append((pid, sig)))
    monkeypatch.setattr(mls_module.time, "sleep", lambda dt: sleeps.append(dt))

    assert mls_module.close_error_dialogs() is True
    assert killed == [(888, signal.SIGTERM)]
    assert len(sleeps) == 1
