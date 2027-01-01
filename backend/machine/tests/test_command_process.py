"""A hanging LinuxCNC call must not stop this process, nor the stop lane.

The worker runs with a fake ``linuxcnc`` module whose calls really block,
as the C++ module does (the mock's return at once)."""
from __future__ import annotations

import sys
import threading
import time

import pytest

from hardware.Connection import channel_cmd as cmd_mod
from hardware.Connection.command_process import WORKER, CommandProcess
from hardware.Connection.errors import CommandRejectedError, CommandTimeoutError, LinuxCNCUnavailableError

FAKE = '''
import os, time
LOG = os.environ["FAKE_LOG"]
RCS_DONE, RCS_EXEC = 1, 2
class _Stat:
    echo_serial_number = 0
    busy_until = 0
    @property
    def state(self): return RCS_EXEC if time.monotonic() < self.busy_until else RCS_DONE
    def poll(self): pass
class _Command:
    serial = 0
    def _take(self, *what):
        self.serial += 1
        _Stat.echo_serial_number = self.serial
        with open(LOG, "a") as f: f.write(repr(what) + "\\n")
        if what == ("mode", 99): _Stat.busy_until = time.monotonic() + 2
    def jog(self, *a): self._take("jog", *a)
    def abort(self): self._take("abort")
    def mode(self, m): self._take("mode", m)
    def mdi(self, line):
        self._take("mdi", line)
        if line == "LOST": _Stat.echo_serial_number = 0
        if line == "NOISE": os.write(1, b"C++ prints this\\n")
        if line == "RAISE": raise ValueError("bad line")
        if line == "DIE": os._exit(1)
        if line == "DIE SLOWLY":
            os.closerange(1, 100)
            time.sleep(5)
def command():
    if os.environ.get("FAKE_DOWN"): raise RuntimeError("no emcCommand buffer")
    return _Command()
stat = _Stat
'''


@pytest.fixture()
def log(tmp_path, monkeypatch):
    (tmp_path / "linuxcnc.py").write_text(FAKE, encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "log"))
    return tmp_path / "log"


@pytest.fixture()
def lanes(log, monkeypatch):
    normal, stop = CommandProcess(), CommandProcess()
    monkeypatch.setattr(cmd_mod, "get_cmd_channel", lambda: normal)
    monkeypatch.setattr(cmd_mod, "get_stop_channel", lambda: stop)
    yield normal, stop
    normal._kill()
    stop._kill()


def test_a_long_wait_freezes_neither_the_process_nor_a_stop(lanes, log):
    waiting = threading.Thread(target=cmd_mod.execute_sync_cmd, args=("mode", 3.0, 99))
    waiting.start()
    time.sleep(0.2)

    ticks = []
    end = time.monotonic() + 0.5
    while time.monotonic() < end:
        ticks.append(time.monotonic())
        time.sleep(0.01)
    assert max(b - a for a, b in zip(ticks, ticks[1:])) < 0.1

    begun = time.monotonic()
    cmd_mod.execute_stop_cmd("jog", 0, 0, 0, 1)
    assert time.monotonic() - begun < 0.1
    assert waiting.is_alive()
    assert "('jog', 0, 0, 1)" in log.read_text()
    waiting.join()


def test_a_wait_ends_in_time(lanes):
    lanes[0].mode(99)
    assert lanes[0].wait_complete(0.05) == -1


def test_an_untaken_command_is_an_error(lanes):
    with pytest.raises(CommandTimeoutError):
        lanes[0].mdi("LOST")


def test_an_error_and_foreign_output_do_not_break_the_channel(lanes):
    with pytest.raises(Exception, match="bad line"):
        lanes[0].mdi("RAISE")
    lanes[0].mdi("NOISE")
    assert lanes[0].wait_complete(0) == 1
    assert lanes[0].serial == 2


@pytest.mark.parametrize("line", ["DIE", "DIE SLOWLY"])
def test_a_dead_worker_is_started_again(lanes, line):
    """Also while the system still lists the dying process as running."""
    with pytest.raises(Exception, match="ended"):
        lanes[0].mdi(line)
    lanes[0].mode(1)
    assert lanes[0].serial == 1


def test_a_hanging_worker_is_replaced(lanes, monkeypatch):
    lanes[0].mode(99)
    monkeypatch.setattr("hardware.Connection.command_process.CALL_TIMEOUT_S", -4.8)
    begun = time.monotonic()
    with pytest.raises(CommandTimeoutError):
        lanes[0].wait_complete(5)
    assert time.monotonic() - begun < 2
    monkeypatch.undo()


def test_linuxcnc_not_running(log, monkeypatch):
    monkeypatch.setenv("FAKE_DOWN", "1")
    with pytest.raises(LinuxCNCUnavailableError, match="emcCommand"):
        CommandProcess([sys.executable, str(WORKER)])


def test_unknown_commands_are_unknown_here_too(lanes):
    assert not hasattr(lanes[0], "no_such_command")


def test_a_stop_ends_the_whole_sequence(lanes, log):
    with cmd_mod.stoppable_sequence():
        cmd_mod.dispatch_mdi("G1 X1")
        cmd_mod.execute_stop_cmd("abort")
        with pytest.raises(CommandRejectedError, match="operator"):
            cmd_mod.dispatch_mdi("G1 X2")
        with pytest.raises(CommandRejectedError, match="operator"):
            cmd_mod.execute_sync_cmd("mode", 0, 1)
    cmd_mod.dispatch_mdi("G1 X3")  # not part of it
    assert "G1 X2" not in log.read_text() and "G1 X3" in log.read_text()


def test_a_jog_stop_does_not_end_a_sequence(lanes):
    with cmd_mod.stoppable_sequence():
        cmd_mod.execute_stop_cmd("jog", 0, 0, 0, 1)
        cmd_mod.dispatch_mdi("G1 X1")


def test_a_line_the_abort_overtook_is_aborted_too(lanes, log, monkeypatch):
    normal, _stop = lanes
    real = normal._request

    def overtaken(timeout, **request):
        if request.get("call") == "mdi":
            cmd_mod.execute_stop_cmd("abort")
        return real(timeout, **request)

    monkeypatch.setattr(normal, "_request", overtaken)
    with cmd_mod.stoppable_sequence(), pytest.raises(CommandRejectedError, match="operator"):
        cmd_mod.dispatch_mdi("G1 X1")
    assert log.read_text().splitlines()[-2:] == ["('mdi', 'G1 X1')", "('abort',)"]


@pytest.mark.parametrize(("gcodes", "last"), [((910,), "('mdi', 'G90')"), ((900,), "('abort',)")])
def test_a_stopped_sequence_leaves_relative_mode(lanes, log, monkeypatch, gcodes, last):
    stat = type("Stat", (), {"poll": lambda self: None, "task_mode": 3, "estop": 0, "gcodes": gcodes})()
    monkeypatch.setattr(cmd_mod, "get_stat_channel", lambda: stat)
    with cmd_mod.stoppable_sequence():
        cmd_mod.dispatch_mdi("G91")
        cmd_mod.execute_stop_cmd("abort")
    assert log.read_text().splitlines()[-1] == last


@pytest.mark.parametrize("error", [None, CommandTimeoutError("milltask does not answer")])
def test_a_long_typed_command_is_no_error_but_a_lost_one_is(monkeypatch, error):
    import services.machine.StateService as module

    class _Busy:
        mode = staticmethod(lambda m: None)
        wait_complete = staticmethod(lambda t: 1 if t == 5.0 else -1)

        @staticmethod
        def mdi(_line):
            if error:
                raise error

    monkeypatch.setattr(cmd_mod, "get_cmd_channel", lambda: _Busy)
    if error is None:
        module.StateService().run_mdi("M640 P0")
    else:
        with pytest.raises(CommandTimeoutError):
            module.StateService().run_mdi("M640 P0")


def test_a_refused_mdi_line_says_linuxcncs_reason(monkeypatch):
    import services.machine.StateService as module
    from hardware.Connection.errors import CommandRejectedError

    queue = [(13, "a message"), (11, "AMS: the loaded slot is unknown")]
    channel = type("Errors", (), {"poll": lambda self: queue.pop(0) if queue else None})()
    monkeypatch.setattr(module, "get_error_channel", lambda: channel)
    service = module.StateService()
    service._operator_errors.append((0.0, "an old error"))

    def refuse(name, timeout=0, *args):
        if name == "mdi":
            threading.Timer(0.05, service.drain_new_errors).start()  # the telemetry loop
            raise CommandRejectedError("Command execution error")

    monkeypatch.setattr(module, "execute_sync_cmd", refuse)
    with pytest.raises(CommandRejectedError, match="^AMS: the loaded slot is unknown$"):
        service.run_mdi("M640 P0")
    with pytest.raises(CommandRejectedError, match="Command execution error"):
        service.run_mdi("M640 P0")  # no reason came
