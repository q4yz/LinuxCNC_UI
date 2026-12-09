"""A simulated Remora node as an :class:`~io_board.board.Transport`: tests,
and ``component.py --sim`` to wire HAL without the board.

It answers like the firmware (``AMS_PROTOCOL.md``): configure / commit,
inputs (set :attr:`levels`), outputs, moves at constant speed on the
``clock`` (no ramps), stop on an input, halt, enable. :meth:`reset` is a
board restart (``! boot``), :meth:`unplug` a lost link.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from .protocol import (
    FLAG_INPUT_INVERT,
    FLAG_OUTPUT_INVERT,
    FLAG_OUTPUT_SAFE_HIGH,
    MOTOR_ENABLED,
    MOTOR_MOVING,
    MOTOR_ON_INPUT,
    PROTOCOL_VERSION,
    checksum,
)


# @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
def _line(text: str) -> str:
    return f"{text} *{checksum(text):02X}"


@dataclass
class _Motor:
    position: float = 0.0
    target: float = 0.0
    rate: float = 0.0
    since: float = 0.0
    enabled: bool = False
    stop_input: int = -1
    stop_level: bool = False
    on_input: bool = False


class SimulatedNode:
    def __init__(self, clock: Callable[[], float] = time.monotonic, board: str = "Simulated") -> None:
        self.clock = clock
        self.board = board
        #: raw pin levels by input index (before the input's invert)
        self.levels: dict[int, bool] = {}
        #: every line the host sent
        self.lines: list[str] = []
        self.plugged = True
        #: drop the next N replies (a lost line)
        self.drop_replies = 0
        self._out: list[str] = []
        self._last: tuple[str, str] | None = None
        self._state = "boot"
        self._motors: dict[int, _Motor] = {}
        self._inputs: dict[int, int] = {}
        self._outputs: dict[int, int] = {}
        self._set: dict[int, bool] = {}

    # -- the transport ------------------------------------------------------- #

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def write(self, data: bytes) -> None:
        if not self.plugged:
            raise OSError("unplugged")
        for raw in data.decode("ascii").splitlines():
            self._receive(raw)

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def read_line(self, timeout: float) -> str | None:
        if not self.plugged:
            raise OSError("unplugged")
        return self._out.pop(0) if self._out else None

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def close(self) -> None:
        pass

    # -- the test's hands ---------------------------------------------------- #

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def reset(self) -> None:
        self._state = "boot"
        self._motors.clear()
        self._inputs.clear()
        self._outputs.clear()
        self._set.clear()
        self._last = None
        self._out.append(_line("! boot ams 1 " + self.board))

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def unplug(self) -> None:
        self.plugged = False

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def go_safe(self) -> None:
        """The host was silent for 1 s."""
        now = self.clock()
        for motor in self._motors.values():
            self._settle(motor, now)
            motor.target, motor.enabled = motor.position, False
        self._set = {i: bool(flags & FLAG_OUTPUT_SAFE_HIGH) for i, flags in self._outputs.items()}
        self._state = "safe"
        self._out.append(_line("! safe"))

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def output(self, index: int) -> bool:
        """The output's logical value (before its invert)."""
        return self._set.get(index, False)

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def pin_level(self, index: int) -> bool:
        """The output pin's electrical level."""
        return self.output(index) != bool(self._outputs.get(index, 0) & FLAG_OUTPUT_INVERT)

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def position(self, index: int) -> int:
        motor = self._motors[index]
        self._settle(motor, self.clock())
        return round(motor.position)

    # -- the node ------------------------------------------------------------- #

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def _input(self, index: int) -> bool:
        return self.levels.get(index, False) != bool(self._inputs.get(index, 0) & FLAG_INPUT_INVERT)

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def _settle(self, motor: _Motor, now: float) -> None:
        if motor.position == motor.target:
            return
        step = motor.rate * (now - motor.since)
        motor.since = now
        distance = motor.target - motor.position
        motor.position = motor.target if abs(distance) <= step else motor.position + (step if distance > 0 else -step)
        if 0 <= motor.stop_input and self._input(motor.stop_input) == motor.stop_level:
            motor.target, motor.on_input = motor.position, True

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def _receive(self, raw: str) -> None:
        text = raw.strip()
        self.lines.append(text)
        star = text.rfind(" *")
        if star < 0 or checksum(text[:star]) != int(text[star + 2:], 16):
            return
        parts = text[:star].split()
        seq, cmd, args = parts[0], parts[1], parts[2:]
        if self._last is not None and self._last[0] == seq:
            reply = self._last[1]
        else:
            reply = _line(f"{seq} {self._command(cmd, args)}")
            self._last = (seq, reply)
        if self.drop_replies:
            self.drop_replies -= 1
            return
        self._out.append(reply)

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def _command(self, cmd: str, a: list[str]) -> str:
        now = self.clock()
        for motor in self._motors.values():
            self._settle(motor, now)
        if cmd == "HELLO":
            return f"ok ams {PROTOCOL_VERSION} {self.board} {self._state}"
        if cmd == "STATUS":
            inputs = sum(1 << i for i in self._inputs if self._input(i))
            outputs = sum(1 << i for i, on in self._set.items() if on)
            motors = " ".join(
                f"{round(m.position)}:{(MOTOR_MOVING if m.position != m.target else 0) | (MOTOR_ENABLED if m.enabled else 0) | (MOTOR_ON_INPUT if m.on_input else 0)}"
                for _, m in sorted(self._motors.items()))
            return f"ok {self._state} {inputs:X} {outputs:X}" + (f" {motors}" if motors else "")
        if cmd == "CLEAR":
            self.reset()
            self._out.clear()
            return "ok"
        if cmd in ("MOTOR", "INPUT", "OUTPUT"):
            if self._state not in ("boot", "config"):
                return "err state configured"
            index = int(a[0])
            if cmd == "MOTOR":
                self._motors[index] = _Motor()
            elif cmd == "INPUT":
                self._inputs[index] = int(a[2])
            else:
                self._outputs[index] = int(a[2])
                self._set[index] = bool(int(a[2]) & FLAG_OUTPUT_SAFE_HIGH)
            self._state = "config"
            return "ok"
        if cmd == "COMMIT":
            self._state = "run"
            return f"ok {len(self._motors)} {len(self._inputs)} {len(self._outputs)}"
        if self._state == "safe":
            self._state = "run"
        if self._state != "run":
            return "err state not configured"
        if cmd == "HALT":
            for m in self._motors.values():
                m.target, m.enabled = m.position, False
            return "ok"
        if cmd == "SET":
            index = int(a[0])
            if index not in self._outputs:
                return "err index no such output"
            self._set[index] = a[1] != "0"
            return "ok"
        motor = self._motors.get(int(a[0])) if a else None
        if motor is None:
            return "err index no such motor"
        if cmd == "ENABLE":
            motor.enabled = a[1] != "0"
            if not motor.enabled:
                motor.target = motor.position
            return "ok"
        if cmd == "STOP":
            motor.target = motor.position
            return "ok"
        if cmd == "MOVE":
            if motor.position != motor.target:
                return "err busy motor is moving"
            motor.target = motor.position + int(a[1])
            motor.rate, motor.since, motor.enabled, motor.on_input = float(a[2]), now, True, False
            motor.stop_input, motor.stop_level = (int(a[4]), a[5] != "0") if len(a) >= 6 else (-1, False)
            return "ok"
        return f"err unknown {cmd}"


__all__ = ["SimulatedNode"]
