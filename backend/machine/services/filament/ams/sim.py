"""A simulated Remora AMS node, as a transport for :class:`.client.AmsClient`
(tests, UI work without the board).

It answers the protocol like the firmware (``AMS_PROTOCOL.md``): configure /
commit, moves at constant speed in real time (``speedup`` faster), stop,
enable; protocol 2's ``GATE`` (:attr:`SimulatedAmsNode.gate_on`), ``ADC``
(:attr:`SimulatedAmsNode.analog`) and ``FOLLOW`` (fed at the demand's speed
while the test sets the sensor; the limit as on the node). The watchdog is
left out. Every slot has filament; the furthest-fed
slot's tip is :meth:`filament_at` for the simulated toolhead / hub sensors.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any

from io_board.protocol import (  # noqa: F401 - parse_line for tests
    PROTOCOL_VERSION,
    checksum,
    parse_line,
)


# @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
def _reply(seq: str, body: str) -> bytes:
    text = f"{seq} {body}"
    return f"{text} *{checksum(text):02X}\n".encode("ascii")


@dataclass
class _Motor:
    step: str
    enabled: bool = False
    position: float = 0.0          # steps at the start of the move
    start: float = 0.0
    steps: int = 0
    rate: float = 0.0
    #: FOLLOW: (source, setpoint, band, speed, limit) and the steps fed saturated
    follow: tuple[str, int, int, float, int] | None = None
    limit_hit: bool = False
    saturated: float = 0.0

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    def now(self, clock: float) -> float:
        if not self.steps:
            return self.position
        done = min(abs(self.steps), self.rate * (clock - self.start))
        return self.position + (done if self.steps > 0 else -done)

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    def moving(self, clock: float) -> bool:
        return bool(self.steps) and self.rate * (clock - self.start) < abs(self.steps)


class SimulatedAmsNode:
    def __init__(self, config: Any = None, *, speedup: float = 1.0, board: str = "Simulated") -> None:
        self.config = config
        self.speedup = speedup
        self.board = board
        self._out = b""
        self._in = b""
        self._open = False
        self._state = "boot"
        self._motors: dict[int, _Motor] = {}
        self._inputs: dict[int, str] = {}
        #: every slot loaded (the slot sensors)
        self.slot_filament: dict[int, bool] = {}
        self.lines: list[str] = []
        self._last: tuple[str, bytes] | None = None
        #: the ``GATE`` pin (None: none) and its level, set by tests
        self.gate_pin: str | None = None
        self.gate_on = True
        #: ``ADC`` channel -> pin, and the value (0 ... 1) tests set
        self.adc: dict[int, str] = {}
        self.analog: dict[int, float] = {}
        #: input index -> level for inputs other than the slot sensors
        self.input_levels: dict[int, bool] = {}
        #: unsolicited lines (``! ...``) waiting for the reader
        self.events: list[str] = []

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    def _clock(self) -> float:
        return time.monotonic() * self.speedup

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    @property
    def gated(self) -> bool:
        return self._state == "run" and self.gate_pin is not None and not self.gate_on

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    def _input(self, index: int) -> bool:
        if index in self.input_levels:
            return self.input_levels[index]
        return index in self._inputs and self.slot_filament.get(index, True)

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    def _event(self, text: str) -> None:
        self._out += f"! {text} *{checksum('! ' + text):02X}\n".encode("ascii")

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    @staticmethod
    def _flags(m: _Motor, clock: float) -> int:
        return ((1 if m.moving(clock) else 0) | (2 if m.enabled else 0) | (8 if m.follow else 0)
                | (16 if m.limit_hit else 0))

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    def tick(self, dt: float) -> None:
        """Advance the gate and the FOLLOW loops by ``dt`` seconds (tests)."""
        clock = self._clock()
        if self.gated:
            for m in self._motors.values():
                if m.steps or m.follow or m.enabled:
                    m.position, m.steps, m.enabled, m.follow = m.now(clock), 0, False, None
        for index, m in self._motors.items():
            if m.follow is None:
                continue
            source, setpoint, band, speed, limit = m.follow
            if source.startswith("A"):
                value = self.analog.get(int(source[1:]), 0.0) * 10000
                demand = min(1.0, max(0.0, (value - setpoint) / band)) if band else 0.0
            else:
                demand = 1.0 if self._input(int(source[1:])) else 0.0
            fed = demand * speed * dt * self.speedup
            m.position += fed
            m.saturated = m.saturated + fed if demand >= 0.95 else 0.0
            if limit and m.saturated >= limit:
                m.follow, m.limit_hit = None, True
                self._event(f"follow {index} limit")

    # -- the transport ------------------------------------------------------ #

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def open(self) -> None:
        self._open = True

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def close(self) -> None:
        self._open = False

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def write(self, data: bytes) -> None:
        if not self._open:
            raise OSError("AMS port not open")
        self._in += data
        while b"\n" in self._in:
            raw, self._in = self._in.split(b"\n", 1)
            self._line(raw.decode("ascii"))

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def read(self) -> bytes:
        if not self._open:
            raise OSError("AMS port not open")
        if not self._out:
            await asyncio.sleep(0.005)
        data, self._out = self._out, b""
        return data

    # -- the node ---------------------------------------------------------- #

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    def _line(self, raw: str) -> None:
        text = raw.strip()
        self.lines.append(text)
        star = text.rfind(" *")
        if star < 0 or checksum(text[:star]) != int(text[star + 2:], 16):
            return
        parts = text[:star].split()
        seq, cmd, args = parts[0], parts[1], parts[2:]
        if self._last is not None and self._last[0] == seq:
            self._out += self._last[1]
            return
        reply = _reply(seq, self._command(cmd, args))
        self._last = (seq, reply)
        self._out += reply

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    def _command(self, cmd: str, a: list[str]) -> str:
        clock = self._clock()
        self.tick(0.0)
        state = "gated" if self.gated else self._state
        if cmd == "HELLO":
            return f"ok ams {PROTOCOL_VERSION} {self.board} {state}"
        if cmd == "STATUS":
            inputs = sum(1 << i for i in set(self._inputs) | set(self.input_levels) if self._input(i))
            motors = " ".join(f"{round(m.now(clock))}:{self._flags(m, clock)}" for _, m in sorted(self._motors.items()))
            analog = " ".join(f"a{i}:{round(self.analog.get(i, 0.0) * 10000)}" for i in sorted(self.adc))
            return f"ok {state} {inputs:X} 0" + "".join(f" {x}" for x in (motors, analog) if x)
        if cmd == "CLEAR":
            self._motors.clear()
            self._inputs.clear()
            self.adc.clear()
            self.gate_pin = None
            self._state = "boot"
            return "ok"
        if cmd == "GATE":
            self.gate_pin = a[0]
            self._state = "config"
            return "ok"
        if cmd == "ADC":
            self.adc[int(a[0])] = a[1]
            self._state = "config"
            return "ok"
        if cmd == "MOTOR":
            self._motors[int(a[0])] = _Motor(step=a[1])
            self._state = "config"
            return "ok"
        if cmd == "INPUT":
            self._inputs[int(a[0])] = a[1]
            self._state = "config"
            return "ok"
        if cmd == "COMMIT":
            self._state = "run"
            return f"ok {len(self._motors)} {len(self._inputs)} 0"
        if self._state != "run":
            return "err state not configured"
        if cmd == "HALT":
            for m in self._motors.values():
                m.position, m.steps, m.enabled, m.follow = m.now(clock), 0, False, None
            return "ok"
        index = int(a[0]) if a else -1
        motor = self._motors.get(index)
        if motor is None:
            return "err index no such motor"
        starts = cmd == "MOVE" or (cmd in ("ENABLE", "FOLLOW") and len(a) > 1 and a[1] != "0")
        if starts and self.gated:
            return "err gate the enable input is off"
        if cmd == "ENABLE":
            if a[1] == "0":
                motor.position, motor.steps, motor.follow = motor.now(clock), 0, None
            motor.enabled = a[1] != "0"
            return "ok"
        if cmd == "STOP":
            motor.position, motor.steps, motor.follow = motor.now(clock), 0, None
            return "ok"
        if cmd == "FOLLOW":
            if a[1] == "0":
                motor.follow = None
                return "ok"
            if motor.moving(clock):
                return "err busy motor is moving"
            motor.position, motor.steps = motor.now(clock), 0
            motor.follow = (a[1], int(a[2]), int(a[3]), float(a[4]), int(a[6]))
            motor.enabled, motor.limit_hit, motor.saturated = True, False, 0.0
            return "ok"
        if cmd == "MOVE":
            if motor.follow is not None:
                return "err busy motor is following"
            if motor.moving(clock):
                return "err busy motor is moving"
            motor.position = motor.now(clock)
            motor.steps, motor.rate, motor.start, motor.enabled = int(a[1]), float(a[2]), clock, True
            return "ok"
        return f"err unknown {cmd}"

    # -- the simulated filament path ----------------------------------------- #

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    def filament_at(self, distance_mm: float) -> bool:
        """The furthest-fed slot's tip reached ``distance_mm`` from the unit."""
        if self.config is None or self.config.ams is None:
            return False
        clock = self._clock()
        for slot in self.config.ams.slots:
            motor = self._motors.get(slot.index)
            if motor is not None and motor.now(clock) / slot.steps_per_mm >= distance_mm:
                return True
        return False


__all__ = ["SimulatedAmsNode"]
