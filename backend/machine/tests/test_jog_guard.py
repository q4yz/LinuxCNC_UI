"""A continuous jog ends whatever hangs: the backend's half of the guard."""
from __future__ import annotations

import asyncio
import threading
import time

import pytest

from hal_service import JogService as jog
from hardware.Connection.errors import CommandTimeoutError
from services.motion.JogGuard import JogGuard, JogGuardPins


class _Pin:
    def __init__(self) -> None:
        self.value = False
        self.changes = 0

    def set_value(self, value: bool) -> None:
        self.changes += value != self.value
        self.value = value


class _Machine:
    """What was sent, and hooks to delay or refuse it."""

    def __init__(self) -> None:
        self.sent: list[tuple[object, ...]] = []
        self.on_jog = lambda: None
        self.on_stop = lambda: None

    def sync(self, name: str, _timeout: float = 0, *args: object) -> None:
        if name == "jog":
            self.on_jog()
        self.sent.append((name, *args))

    def stop(self, name: str, _timeout: float = 0, *args: object) -> None:
        self.on_stop()
        self.sent.append(("stop", args[-1]))

    def stops(self) -> list[object]:
        return [axis for kind, axis in (s[:2] for s in self.sent) if kind == "stop"]


@pytest.fixture()
def machine(monkeypatch):
    m = _Machine()
    monkeypatch.setattr(jog, "execute_sync_cmd", m.sync)
    monkeypatch.setattr(jog, "execute_stop_cmd", m.stop)
    guard = JogGuard()
    guard._pins = JogGuardPins(_Pin(), _Pin(), _Pin())
    monkeypatch.setattr(jog, "get_jog_guard", lambda: guard)
    m.pins = guard._pins
    jog.clear_active_jogs()
    jog._pending.clear()
    yield m
    jog.clear_active_jogs()
    jog._pending.clear()


def _refuse() -> None:
    raise CommandTimeoutError("milltask does not answer")


def test_the_guard_runs_from_the_jog_to_its_confirmed_stop(machine):
    machine.on_jog = lambda: machine.sent.append(("armed", machine.pins.active.value))
    jog.jog_axis({0: 10.0, 1: 5.0}, 0)
    assert ("armed", True) in machine.sent
    jog.jog_stop([0])
    assert machine.pins.active.value  # Y still jogs
    jog.jog_stop([1])
    assert not machine.pins.active.value and not machine.pins.halt.value


def test_only_a_keep_alive_of_a_running_jog_beats(machine):
    jog.jog_keepalive([0])
    assert machine.pins.heartbeat.changes == 0
    jog.jog_axis({0: 10.0}, 0)
    before = machine.pins.heartbeat.changes
    jog.jog_keepalive([0])
    assert machine.pins.heartbeat.changes == before + 1


def test_a_step_jog_is_not_guarded(machine):
    jog.jog_axis({0: 10.0}, 1.0)
    assert not machine.pins.active.value and machine.pins.active.changes == 0


def test_a_refused_stop_halts_in_hal_and_is_repeated(machine):
    jog.jog_axis({0: 10.0}, 0)
    machine.on_stop = _refuse
    with pytest.raises(CommandTimeoutError):
        jog.jog_stop([0])
    assert machine.pins.halt.value and machine.pins.active.value
    assert jog.failed_stops() == [0]

    from services.motion import jog_watchdog

    async def tick() -> None:
        task = asyncio.ensure_future(jog_watchdog._loop())
        await asyncio.sleep(0.25)
        assert machine.pins.halt.value
        machine.on_stop = lambda: None
        await asyncio.sleep(0.25)
        task.cancel()

    asyncio.run(tick())
    assert jog.failed_stops() == [] and not machine.pins.halt.value and not machine.pins.active.value


def test_one_refused_stop_does_not_keep_the_other_axis_running(machine):
    jog.jog_axis({0: 10.0, 1: 5.0}, 0)
    answers = iter([_refuse, lambda: None])
    machine.on_stop = lambda: next(answers)()
    with pytest.raises(CommandTimeoutError):
        jog.jog_stop([0, 1])
    assert machine.stops() == [1]


def test_a_slow_stop_is_done_by_hal_first(machine):
    jog.jog_axis({0: 10.0}, 0)
    go = threading.Event()
    machine.on_stop = lambda: go.wait(5)
    stopping = threading.Thread(target=jog.jog_stop, args=([0],))
    begun = time.monotonic()
    stopping.start()
    while not machine.pins.halt.value and time.monotonic() - begun < 2:
        time.sleep(0.005)
    assert time.monotonic() - begun < 0.5
    go.set()
    stopping.join()
    assert not machine.pins.halt.value and not machine.pins.active.value


def test_released_while_the_jog_is_being_sent(machine):
    machine.on_jog = lambda: jog.jog_stop([0])
    jog.jog_axis({0: 10.0}, 0)
    assert machine.sent[-1] == ("stop", 0)  # the last word, after the jog
    assert not machine.pins.active.value


def test_released_before_the_jog_was_sent(machine):
    claims = jog.claim_jog([0])
    jog.jog_stop([0])
    assert machine.pins.active.value  # until the jog command is settled
    jog.jog_axis({0: 10.0}, 0, claims)
    assert not [s for s in machine.sent if s[0] == "jog"]
    assert not machine.pins.active.value


def test_a_jog_with_no_answer_is_stopped(machine):
    machine.on_jog = _refuse
    with pytest.raises(CommandTimeoutError):
        jog.jog_axis({0: 10.0}, 0)
    assert machine.stops() == [0] and jog.snapshot_active_jogs() == {}
    assert not machine.pins.active.value


def test_the_socket_takes_the_stop_while_the_jog_hangs(machine):
    from services.motion.AxisService import AxisService

    go = threading.Event()
    machine.on_jog = lambda: go.wait(5)
    service = AxisService.__new__(AxisService)

    async def press_and_release() -> float:
        begun = time.monotonic()
        await service.dispatch_inbound({"type": "jog_axis", "velocities": {"0": 10}, "distance": 0})
        await service.dispatch_inbound({"type": "jog_stop", "axes": [0]})
        return time.monotonic() - begun

    try:
        assert asyncio.run(press_and_release()) < 0.3
        assert machine.stops() == [0]
    finally:
        go.set()
    end = time.monotonic() + 2
    while machine.pins.active.value and time.monotonic() < end:
        time.sleep(0.01)
    assert machine.stops()[-1] == 0 and not machine.pins.active.value
