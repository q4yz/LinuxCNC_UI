"""One ``[io_board]``: its inputs, outputs and motors as HAL pins, kept in step
with a Remora node over a serial line (``AMS_PROTOCOL.md``).

Not realtime: the node is polled every ``period`` (STATUS), and a changed
output, a ``start`` / ``stop`` edge or an ``enable`` change becomes one
command. The node makes its own step pulses, so a motor is driven by moves
(``steps``, ``speed``, ``accel``, optionally stopping on one of the board's
inputs), never by its step pin.

HAL pins (component ``io-<name>``; ``<in>`` / ``<out>`` / ``<motor>`` are the
names given on the command line):

======================  ====  ===  =============================================
pin                     type  dir
======================  ====  ===  =============================================
connected               bit   out  configured and answering
halt                    bit   in   rising edge: every motor stops at once
<in>.in / <in>.in-not   bit   out  the input (after its ``!``); Low while lost
<out>.out               bit   in   the output (the node applies its ``!``)
<motor>.steps           s32   in   the next move, signed (direction)
<motor>.speed           float in   steps/s
<motor>.accel           float in   steps/s², 0: start at full speed
<motor>.stop-input      s32   in   the input (index, command-line order) that
                                   ends the move, -1: none
<motor>.stop-level      bit   in   ... when it reads this level
<motor>.start           bit   in   rising edge: run the move
<motor>.stop            bit   in   rising edge: decelerate and stop
<motor>.enable          bit   in   driver enable (a move enables it too)
<motor>.position        s32   out  steps since the board was configured
<motor>.moving          bit   out
<motor>.done            bit   out  the last move has ended (cleared by start)
<motor>.on-input        bit   out  ... because its stop input was reached
<motor>.enabled         bit   out
<motor>.error           bit   out  the board refused the last start (busy, ...)
======================  ====  ===  =============================================

While the link is down every input reads Low (``connected`` 0); the node
itself stops and disables its motors and sets its outputs to their safe
level after 1 s without a command.
"""
from __future__ import annotations

import argparse
import logging
import time
from collections.abc import Callable, MutableMapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from .protocol import (
    MAX_INPUTS,
    MAX_MOTORS,
    MAX_OUTPUTS,
    AmsStatus,
    encode_line,
    parse_line,
)

logger = logging.getLogger("io_board")

DEFAULT_BAUD = 115200
#: STATUS poll period (s): well inside the node's 1 s host watchdog
DEFAULT_PERIOD = 0.05
#: how long one command waits for its reply, and how often it is sent
REPLY_TIMEOUT = 0.3
RETRIES = 3
#: between two connect attempts (s)
RECONNECT_DELAY = 1.0

PinValue = bool | int | float


class Transport(Protocol):
    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def write(self, data: bytes) -> None: ...

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def read_line(self, timeout: float) -> str | None: ...

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def close(self) -> None: ...


class LinkError(Exception):
    """No (valid) answer from the board."""


class CommandError(Exception):
    """The board answered ``err <code> <text>``."""

    def __init__(self, command: str, code: str, text: str) -> None:
        super().__init__(f"{command}: {code} {text}".strip())
        self.code = code


@dataclass(frozen=True)
class InputSpec:
    name: str
    pin: str
    flags: int


@dataclass(frozen=True)
class OutputSpec:
    name: str
    pin: str
    flags: int


@dataclass(frozen=True)
class MotorSpec:
    name: str
    step: str
    dir: str
    enable: str
    flags: int


@dataclass(frozen=True)
class BoardSpec:
    name: str
    serial: str
    baud: int
    period: float
    inputs: tuple[InputSpec, ...]
    outputs: tuple[OutputSpec, ...]
    motors: tuple[MotorSpec, ...]

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    @staticmethod
    def _named(text: str) -> tuple[str, str, int]:
        """``NAME=PINS[:FLAGS]`` -> (name, pins, flags)."""
        name, sep, rest = text.partition("=")
        if not sep or not name or not rest:
            raise ValueError(f"expected NAME=PIN[:FLAGS], got {text!r}")
        pins, _, flags = rest.partition(":")
        return name, pins, int(flags or 0)

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    @classmethod
    def from_args(cls, argv: Sequence[str]) -> BoardSpec:
        parser = argparse.ArgumentParser(prog="io_board", description=__doc__.split("\n\n")[0])
        parser.add_argument("--name", required=True, help="the board's name: HAL component io-<name>")
        parser.add_argument("--serial", required=True, help="serial device (a /dev/serial/by-id path)")
        parser.add_argument("--baud", type=int, default=DEFAULT_BAUD)
        parser.add_argument("--period", type=float, default=DEFAULT_PERIOD, help="poll period (s)")
        parser.add_argument("--input", action="append", default=[], metavar="NAME=PIN[:FLAGS]")
        parser.add_argument("--output", action="append", default=[], metavar="NAME=PIN[:FLAGS]")
        parser.add_argument("--motor", action="append", default=[], metavar="NAME=STEP,DIR,ENABLE[:FLAGS]")
        args = parser.parse_args(list(argv))
        inputs = tuple(InputSpec(*cls._named(text)) for text in args.input)
        outputs = tuple(OutputSpec(*cls._named(text)) for text in args.output)
        motors = []
        for text in args.motor:
            name, pins, flags = cls._named(text)
            parts = pins.split(",")
            if len(parts) != 3:
                raise ValueError(f"motor {name}: expected STEP,DIR,ENABLE, got {pins!r}")
            motors.append(MotorSpec(name, parts[0], parts[1], parts[2], flags))
        spec = cls(args.name, args.serial, args.baud, args.period, inputs, outputs, tuple(motors))
        spec.check()
        return spec

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def check(self) -> None:
        for kind, items, limit in (("inputs", self.inputs, MAX_INPUTS), ("outputs", self.outputs, MAX_OUTPUTS),
                                   ("motors", self.motors, MAX_MOTORS)):
            if len(items) > limit:
                raise ValueError(f"io_board {self.name}: {len(items)} {kind}, the board has at most {limit}")
        names = [item.name for item in (*self.inputs, *self.outputs, *self.motors)]
        twice = sorted({name for name in names if names.count(name) > 1})
        if twice:
            raise ValueError(f"io_board {self.name}: names used twice: {', '.join(twice)}")

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def configuration(self) -> list[str]:
        """The commands that configure the board, ``CLEAR`` ... ``COMMIT``."""
        lines = ["CLEAR"]
        lines += [f"MOTOR {i} {m.step} {m.dir} {m.enable} {m.flags}" for i, m in enumerate(self.motors)]
        lines += [f"INPUT {i} {p.pin} {p.flags}" for i, p in enumerate(self.inputs)]
        lines += [f"OUTPUT {i} {p.pin} {p.flags}" for i, p in enumerate(self.outputs)]
        return [*lines, "COMMIT"]

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def pins(self) -> list[tuple[str, str, str]]:
        """Every HAL pin: (name, type ``bit`` / ``s32`` / ``float``, ``in`` / ``out``)."""
        pins = [("connected", "bit", "out"), ("halt", "bit", "in")]
        for p in self.inputs:
            pins += [(f"{p.name}.in", "bit", "out"), (f"{p.name}.in-not", "bit", "out")]
        pins += [(f"{p.name}.out", "bit", "in") for p in self.outputs]
        for m in self.motors:
            pins += [(f"{m.name}.{pin}", kind, "in") for pin, kind in (
                ("steps", "s32"), ("speed", "float"), ("accel", "float"), ("stop-input", "s32"),
                ("stop-level", "bit"), ("start", "bit"), ("stop", "bit"), ("enable", "bit"))]
            pins += [(f"{m.name}.{pin}", kind, "out") for pin, kind in (
                ("position", "s32"), ("moving", "bit"), ("done", "bit"), ("on-input", "bit"),
                ("enabled", "bit"), ("error", "bit"))]
        return pins


# @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
def default_pins(spec: BoardSpec) -> dict[str, PinValue]:
    """The pins' start values (what HAL gives a new pin), ``stop-input`` -1."""
    values: dict[str, PinValue] = {}
    for name, kind, _ in spec.pins():
        values[name] = False if kind == "bit" else 0.0 if kind == "float" else 0
    for m in spec.motors:
        values[f"{m.name}.stop-input"] = -1
    return values


class IoBoard:
    """The pins <-> the board, one :meth:`step` per period."""

    def __init__(
        self,
        spec: BoardSpec,
        pins: MutableMapping[str, PinValue],
        open_transport: Callable[[], Transport],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.spec = spec
        self.pins = pins
        self._open = open_transport
        self._clock = clock
        self._link: Transport | None = None
        self._seq = 0
        self._next_try = 0.0
        self._reconfigure = False
        #: in-pin values seen at the last step (edges, changes)
        self._seen: dict[str, PinValue] = {}
        #: motors whose move is still to be reported done
        self._running: set[str] = set()

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    @property
    def connected(self) -> bool:
        return self._link is not None

    # -- one cycle ----------------------------------------------------------- #

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def step(self) -> None:
        try:
            if self._link is None:
                if self._clock() < self._next_try:
                    return
                self._connect()
            elif self._reconfigure:
                self._configure()
            self._apply()
            self._poll()
        except (OSError, LinkError) as exc:
            self._drop(str(exc) or type(exc).__name__)

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def close(self) -> None:
        if self._link is not None:
            self._link.close()
            self._link = None

    # -- link ---------------------------------------------------------------- #

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def _connect(self) -> None:
        self._next_try = self._clock() + RECONNECT_DELAY
        self._link = self._open()
        try:
            hello = self.command("HELLO")
            logger.info("io_board %s: %s", self.spec.name, " ".join(hello))
            self._configure()
        except Exception:
            self.close()
            raise

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def _configure(self) -> None:
        self._reconfigure = False
        for line in self.spec.configuration():
            self.command(line)
        # every output and enable is sent again by _apply
        self._seen = {}
        self._running.clear()
        self.pins["connected"] = True

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def _drop(self, why: str) -> None:
        if self._link is not None:
            logger.warning("io_board %s: link lost (%s)", self.spec.name, why)
        self.close()
        self.pins["connected"] = False
        for p in self.spec.inputs:
            self.pins[f"{p.name}.in"] = False
            self.pins[f"{p.name}.in-not"] = True
        for m in self.spec.motors:
            self.pins[f"{m.name}.moving"] = False
            self.pins[f"{m.name}.enabled"] = False
        self._running.clear()

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def command(self, command: str) -> tuple[str, ...]:
        """Send one command, return its ``ok`` values; the same ``seq`` is
        sent again on a lost reply (the node answers it once)."""
        if self._link is None:
            raise LinkError("not connected")
        self._seq = (self._seq + 1) % 256
        data = encode_line(self._seq, command)
        for _ in range(RETRIES):
            self._link.write(data)
            deadline = self._clock() + REPLY_TIMEOUT
            while (left := deadline - self._clock()) > 0:
                raw = self._link.read_line(left)
                if raw is None:
                    break
                line = parse_line(raw)
                if line is None:
                    continue
                if line.seq is None:
                    self._event(line.kind)
                    continue
                if line.seq != self._seq:
                    continue
                if line.kind == "err":
                    code = line.fields[0] if line.fields else "unknown"
                    raise CommandError(command.split()[0], code, " ".join(line.fields[1:]))
                return line.fields
        raise LinkError(f"no reply to {command.split()[0]}")

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def _event(self, kind: str) -> None:
        if kind == "boot" and self.pins.get("connected"):
            logger.warning("io_board %s: the board restarted, configuring it again", self.spec.name)
            self._reconfigure = True
        elif kind == "safe":
            # motors stopped and disabled: send every enable again (a HALT
            # leaves them off until ``enable`` changes, this does not)
            logger.warning("io_board %s: the board went safe (no command for 1 s)", self.spec.name)
            for m in self.spec.motors:
                self._seen.pop(f"{m.name}.enable", None)

    # -- pins -> board ------------------------------------------------------- #

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def _changed(self, pin: str) -> bool:
        value = self.pins[pin]
        changed = self._seen.get(pin) != value
        self._seen[pin] = value
        return changed

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def _rising(self, pin: str) -> bool:
        before = bool(self._seen.get(pin, False))
        value = bool(self.pins[pin])
        self._seen[pin] = value
        return value and not before

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def _apply(self) -> None:
        if self._rising("halt") and self.spec.motors:
            self.command("HALT")
            self._running.clear()
        for i, p in enumerate(self.spec.outputs):
            if self._changed(f"{p.name}.out"):
                self.command(f"SET {i} {1 if self.pins[f'{p.name}.out'] else 0}")
        for i, m in enumerate(self.spec.motors):
            if self._changed(f"{m.name}.enable"):
                self.command(f"ENABLE {i} {1 if self.pins[f'{m.name}.enable'] else 0}")
            if self._rising(f"{m.name}.stop"):
                self.command(f"STOP {i}")
            if self._rising(f"{m.name}.start"):
                self._start(i, m)

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def _start(self, index: int, motor: MotorSpec) -> None:
        p = motor.name
        command = (f"MOVE {index} {int(self.pins[f'{p}.steps'])} {float(self.pins[f'{p}.speed']):g} "
                   f"{float(self.pins[f'{p}.accel']):g}")
        stop_input = int(self.pins[f"{p}.stop-input"])
        if 0 <= stop_input < len(self.spec.inputs):
            command += f" {stop_input} {1 if self.pins[f'{p}.stop-level'] else 0}"
        try:
            self.command(command)
        except CommandError as exc:
            logger.warning("io_board %s: %s %s", self.spec.name, p, exc)
            self.pins[f"{p}.error"] = True
            return
        self.pins[f"{p}.error"] = False
        self.pins[f"{p}.done"] = False
        self.pins[f"{p}.on-input"] = False
        self.pins[f"{p}.moving"] = True
        self._running.add(p)

    # -- board -> pins ------------------------------------------------------- #

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def _poll(self) -> None:
        status = AmsStatus.parse(self.command("STATUS"))
        for i, p in enumerate(self.spec.inputs):
            value = status.input(i)
            self.pins[f"{p.name}.in"] = value
            self.pins[f"{p.name}.in-not"] = not value
        for i, p in enumerate(self.spec.outputs):
            # the board went safe: its outputs are at their safe level
            if bool(status.outputs >> i & 1) != bool(self.pins[f"{p.name}.out"]):
                self._seen.pop(f"{p.name}.out", None)
        for i, m in enumerate(self.spec.motors):
            if i >= len(status.motors):
                break
            motor = status.motors[i]
            self.pins[f"{m.name}.position"] = motor.position
            self.pins[f"{m.name}.moving"] = motor.moving
            self.pins[f"{m.name}.enabled"] = motor.enabled
            if m.name in self._running and not motor.moving:
                self._running.discard(m.name)
                self.pins[f"{m.name}.done"] = True
                self.pins[f"{m.name}.on-input"] = motor.ended_on_input


__all__ = [
    "BoardSpec",
    "CommandError",
    "InputSpec",
    "IoBoard",
    "LinkError",
    "MotorSpec",
    "OutputSpec",
    "Transport",
    "default_pins",
]
