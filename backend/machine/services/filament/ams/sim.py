"""A simulated Remora AMS node, as a transport for :class:`.client.AmsClient`
(tests, UI work without the board).

It answers the protocol like the firmware (``AMS_PROTOCOL.md``): configure /
commit, moves at constant speed in real time (``speedup`` faster), stop,
enable, the watchdog is left out. Every slot has filament; the furthest-fed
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

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    def _clock(self) -> float:
        return time.monotonic() * self.speedup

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
        if cmd == "HELLO":
            return f"ok ams {PROTOCOL_VERSION} {self.board} {self._state}"
        if cmd == "STATUS":
            inputs = sum(1 << i for i in self._inputs if self.slot_filament.get(i, True))
            motors = " ".join(
                f"{round(m.now(clock))}:{(1 if m.moving(clock) else 0) | (2 if m.enabled else 0)}"
                for _, m in sorted(self._motors.items()))
            return f"ok {self._state} {inputs:X} 0" + (f" {motors}" if motors else "")
        if cmd == "CLEAR":
            self._motors.clear()
            self._inputs.clear()
            self._state = "boot"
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
                m.position, m.steps, m.enabled = m.now(clock), 0, False
            return "ok"
        index = int(a[0]) if a else -1
        motor = self._motors.get(index)
        if motor is None:
            return "err index no such motor"
        if cmd == "ENABLE":
            if a[1] == "0":
                motor.position, motor.steps = motor.now(clock), 0
            motor.enabled = a[1] != "0"
            return "ok"
        if cmd == "STOP":
            motor.position, motor.steps = motor.now(clock), 0
            return "ok"
        if cmd == "MOVE":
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
