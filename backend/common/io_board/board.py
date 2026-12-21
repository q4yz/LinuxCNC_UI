"""One ``[io_board]``: its inputs, outputs and motors as HAL pins, kept in step
with a Remora node over a serial line.

Not realtime: the node is polled every ``period`` (STATUS), and a changed
output, a ``start`` / ``stop`` edge, ``enable`` / ``abort`` or a ``cmd.*`` /
``manual.*`` command becomes serial traffic.

HAL pins (component ``io-<name>``):

======================  ====  ===  =============================================
pin                     type  dir
======================  ====  ===  =============================================
connected               bit   out  configured and answering
enable                  bit   in   E-stop gate (default True); False halts all
abort                   bit   in   rising edge stops all; True refuses starts
halt                    bit   in   rising edge: every motor stops at once
cmd.start               bit   in   program command port (level-ack handshake)
cmd.motor               float in   global motor number
cmd.distance            float in   mm, signed
cmd.speed               float in   mm/s
cmd.stop-mode           float in   0 none, 1 stop on TRUE, 2 stop on FALSE
cmd.done                bit   out  True when idle / done; False while moving
cmd.error               bit   out  last move refused, aborted, or failed
cmd.on-sensor           bit   out  ended because stop-ext reached target level
cmd.moved               float out  mm actually moved (signed)
cmd.error-code          float out  0 ok, 1 no motor, 2 gated, 3 aborted, 4 link
manual.*                ...   ...  second command port (UI, lower priority)
<in>.in / <in>.in-not   bit   out  the input (after its ``!``); Low while lost
<out>.out               bit   in   the output (the node applies its ``!``)
<motor>.stop-ext        bit   in   external stop sensor (any MCU via HAL)
<motor>.steps           s32   in   raw move, signed (legacy per-motor interface)
<motor>.speed           float in   steps/s
<motor>.accel           float in   steps/s²
<motor>.stop-input      s32   in   board input index, -1: none
<motor>.stop-level      bit   in   target level
<motor>.start           bit   in   rising edge: run the raw move
<motor>.stop            bit   in   rising edge: decelerate and stop
<motor>.enable          bit   in   driver enable
<motor>.position        s32   out  steps since the board was configured
<motor>.moving          bit   out
<motor>.done            bit   out
<motor>.on-input        bit   out
<motor>.enabled         bit   out
<motor>.error           bit   out
======================  ====  ===  =============================================
"""
from __future__ import annotations

import argparse
import logging
import time
from collections.abc import Callable, MutableMapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from core import motion_io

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
#: STATUS poll period (s): 10 ms for low-latency external sensor stop
DEFAULT_PERIOD = 0.01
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
    motor_id: int = -1
    steps_per_mm: float = 1.0
    accel: float = 500.0


@dataclass
class _ActivePortMove:
    port: str  # "cmd" or "manual"
    index: int
    motor: MotorSpec
    start_pos: int
    stop_mode: int
    stopped_by_sensor: bool = False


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
    @staticmethod
    def _parse_motor(text: str) -> MotorSpec:
        """``NAME=STEP,DIR,ENABLE[:FLAGS[:ID:STEPS_PER_MM:ACCEL]]``."""
        name, sep, rest = text.partition("=")
        if not sep or not name or not rest:
            raise ValueError(f"expected NAME=STEP,DIR,ENABLE[:FLAGS], got {text!r}")
        chunks = rest.split(":")
        parts = chunks[0].split(",")
        if len(parts) != 3:
            raise ValueError(f"motor {name}: expected STEP,DIR,ENABLE, got {chunks[0]!r}")
        flags = int(chunks[1]) if len(chunks) > 1 and chunks[1] else 0
        motor_id = int(chunks[2]) if len(chunks) > 2 and chunks[2] else -1
        steps_per_mm = float(chunks[3]) if len(chunks) > 3 and chunks[3] else 1.0
        accel = float(chunks[4]) if len(chunks) > 4 and chunks[4] else 500.0
        return MotorSpec(name, parts[0], parts[1], parts[2], flags, motor_id, steps_per_mm, accel)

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
        parser.add_argument("--motor", action="append", default=[], metavar="NAME=STEP,DIR,ENABLE[:FLAGS[:ID:SPM:ACCEL]]")
        args = parser.parse_args(list(argv))
        inputs = tuple(InputSpec(*cls._named(text)) for text in args.input)
        outputs = tuple(OutputSpec(*cls._named(text)) for text in args.output)
        motors = tuple(cls._parse_motor(text) for text in args.motor)
        spec = cls(args.name, args.serial, args.baud, args.period, inputs, outputs, motors)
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
        pins: list[tuple[str, str, str]] = [
            ("connected", "bit", "out"),
            ("enable", "bit", "in"),
            ("abort", "bit", "in"),
            ("halt", "bit", "in"),
        ]
        for port in ("cmd", "manual"):
            pins += [
                (f"{port}.start", "bit", "in"),
                (f"{port}.motor", "float", "in"),
                (f"{port}.distance", "float", "in"),
                (f"{port}.speed", "float", "in"),
                (f"{port}.stop-mode", "float", "in"),
                (f"{port}.done", "bit", "out"),
                (f"{port}.error", "bit", "out"),
                (f"{port}.on-sensor", "bit", "out"),
                (f"{port}.moved", "float", "out"),
                (f"{port}.error-code", "float", "out"),
            ]
        for p in self.inputs:
            pins += [(f"{p.name}.in", "bit", "out"), (f"{p.name}.in-not", "bit", "out")]
        pins += [(f"{p.name}.out", "bit", "in") for p in self.outputs]
        for m in self.motors:
            pins += [(f"{m.name}.{pin}", kind, "in") for pin, kind in (
                ("steps", "s32"), ("speed", "float"), ("accel", "float"), ("stop-input", "s32"),
                ("stop-level", "bit"), ("stop-ext", "bit"), ("start", "bit"), ("stop", "bit"), ("enable", "bit"))]
            pins += [(f"{m.name}.{pin}", kind, "out") for pin, kind in (
                ("position", "s32"), ("moving", "bit"), ("done", "bit"), ("on-input", "bit"),
                ("enabled", "bit"), ("error", "bit"))]
        return pins


# @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
def default_pins(spec: BoardSpec) -> dict[str, PinValue]:
    """The pins' start values: ``enable`` True, ``cmd.done`` / ``manual.done`` True, ``stop-input`` -1."""
    values: dict[str, PinValue] = {}
    for name, kind, _ in spec.pins():
        values[name] = False if kind == "bit" else 0.0 if kind == "float" else 0
    values["enable"] = True
    values["cmd.done"] = True
    values["manual.done"] = True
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
        #: motors whose raw per-motor move is still to be reported done
        self._running: set[str] = set()
        #: active move on the program ("cmd") or UI ("manual") command port
        self._active_move: _ActivePortMove | None = None
        #: ports waiting for start==False before asserting done=True (level-ack)
        self._pending_done: set[str] = set()
        #: motor_id -> (local_index, MotorSpec)
        self._motors_by_id: dict[int, tuple[int, MotorSpec]] = {
            m.motor_id: (i, m) for i, m in enumerate(spec.motors) if m.motor_id >= 0
        }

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
        self._seen = {"enable": bool(self.pins.get("enable", True))}
        self._running.clear()
        self._finish_active_move(error=True, error_code=motion_io.ERR_LINK)
        self.pins["connected"] = True
        if not bool(self.pins.get("enable", True)) and self.spec.motors:
            self.command("HALT")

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
        self._finish_active_move(error=True, error_code=motion_io.ERR_LINK)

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
    def _falling(self, pin: str, default: bool = False) -> bool:
        before = bool(self._seen.get(pin, default))
        value = bool(self.pins[pin])
        self._seen[pin] = value
        return (not value) and before

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def _apply(self) -> None:
        # E-stop gate (enable = False): halt all motors and cancel active moves.
        if self._falling("enable", default=True) and self.spec.motors:
            self.command("HALT")
            self._running.clear()
            self._finish_active_move(error=True, error_code=motion_io.ERR_GATED)

        # Abort pin: rising edge stops every motor and cancels active moves.
        if self._rising("abort") and self.spec.motors:
            self.command("HALT")
            self._running.clear()
            self._finish_active_move(error=True, error_code=motion_io.ERR_ABORTED)

        if self._rising("halt") and self.spec.motors:
            self.command("HALT")
            self._running.clear()
            self._finish_active_move(error=True, error_code=motion_io.ERR_ABORTED)

        for i, p in enumerate(self.spec.outputs):
            if self._changed(f"{p.name}.out"):
                self.command(f"SET {i} {1 if self.pins[f'{p.name}.out'] else 0}")

        # Flush any level-ack completions once the caller has cleared start.
        for port in list(self._pending_done):
            if not bool(self.pins.get(f"{port}.start", False)):
                self._pending_done.discard(port)
                self.pins[f"{port}.done"] = True

        # Program port has priority over manual port.
        if self._rising("cmd.start"):
            self._start_port("cmd")
        if self._rising("manual.start"):
            self._start_port("manual")

        for i, m in enumerate(self.spec.motors):
            if self._changed(f"{m.name}.enable"):
                if bool(self.pins.get("enable", True)) or not bool(self.pins[f"{m.name}.enable"]):
                    self.command(f"ENABLE {i} {1 if self.pins[f'{m.name}.enable'] else 0}")
            if self._rising(f"{m.name}.stop"):
                self.command(f"STOP {i}")
            if self._rising(f"{m.name}.start"):
                self._start(i, m)

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def _complete_port(
        self,
        port: str,
        *,
        error: bool = False,
        error_code: int = motion_io.ERR_OK,
        on_sensor: bool = False,
        moved_mm: float = 0.0,
    ) -> None:
        self.pins[f"{port}.error"] = error
        self.pins[f"{port}.error-code"] = float(error_code)
        self.pins[f"{port}.on-sensor"] = on_sensor
        self.pins[f"{port}.moved"] = moved_mm
        if bool(self.pins.get(f"{port}.start", False)):
            self._pending_done.add(port)
        else:
            self._pending_done.discard(port)
            self.pins[f"{port}.done"] = True

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def _stop_ext_triggered(self, motor: MotorSpec, stop_mode: int) -> bool:
        if stop_mode == motion_io.STOP_ON_TRUE:
            return bool(self.pins.get(f"{motor.name}.stop-ext", False))
        if stop_mode == motion_io.STOP_ON_FALSE:
            return not bool(self.pins.get(f"{motor.name}.stop-ext", False))
        return False

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def _start_port(self, port: str) -> None:
        motor_id = round(float(self.pins[f"{port}.motor"]))
        entry = self._motors_by_id.get(motor_id)
        if entry is None:
            return  # another io-<name> board owns this motor number

        # Program port preempts any running manual move; manual port is refused if program move active.
        if port == "manual" and self._active_move is not None and self._active_move.port == "cmd":
            self.pins["manual.done"] = False
            self._complete_port("manual", error=True, error_code=motion_io.ERR_GATED)
            return
        if port == "cmd" and self._active_move is not None and self._active_move.port == "manual":
            self.command(f"STOP {self._active_move.index}")
            self._finish_active_move(error=True, error_code=motion_io.ERR_ABORTED)

        index, motor = entry
        # Acknowledge start by dropping done -> False.
        self._pending_done.discard(port)
        self.pins[f"{port}.done"] = False
        self.pins[f"{port}.error"] = False
        self.pins[f"{port}.on-sensor"] = False
        self.pins[f"{port}.moved"] = 0.0
        self.pins[f"{port}.error-code"] = 0.0

        if not bool(self.pins.get("enable", True)):
            self._complete_port(port, error=True, error_code=motion_io.ERR_GATED)
            return
        if bool(self.pins.get("abort", False)):
            self._complete_port(port, error=True, error_code=motion_io.ERR_ABORTED)
            return

        stop_mode = round(float(self.pins[f"{port}.stop-mode"]))
        # Level-triggered stop: if sensor already matches, end at once with on-sensor=True.
        if self._stop_ext_triggered(motor, stop_mode):
            self._complete_port(port, on_sensor=True, moved_mm=0.0)
            return

        distance = float(self.pins[f"{port}.distance"])
        speed = abs(float(self.pins[f"{port}.speed"]))
        steps = round(distance * motor.steps_per_mm)
        rate = max(1, round(speed * motor.steps_per_mm))
        accel = round(motor.accel * motor.steps_per_mm)
        if steps == 0:
            self._complete_port(port)
            return

        start_pos = int(self.pins.get(f"{motor.name}.position", 0))
        try:
            self.command(f"MOVE {index} {steps} {rate} {accel}")
        except CommandError as exc:
            logger.warning("io_board %s: %s %s", self.spec.name, motor.name, exc)
            self._complete_port(port, error=True, error_code=motion_io.ERR_LINK)
            return

        self.pins[f"{motor.name}.moving"] = True
        self._active_move = _ActivePortMove(port, index, motor, start_pos, stop_mode)

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def _finish_active_move(
        self,
        *,
        error: bool = False,
        error_code: int = motion_io.ERR_OK,
        on_sensor: bool = False,
        moved_mm: float = 0.0,
    ) -> None:
        move = self._active_move
        if move is None:
            return
        self._active_move = None
        self._complete_port(
            move.port,
            error=error,
            error_code=error_code,
            on_sensor=on_sensor,
            moved_mm=moved_mm,
        )

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def _start(self, index: int, motor: MotorSpec) -> None:
        p = motor.name
        if not bool(self.pins.get("enable", True)) or bool(self.pins.get("abort", False)):
            self.pins[f"{p}.error"] = True
            return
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

        move = self._active_move
        if move is not None and move.index < len(status.motors):
            motor_st = status.motors[move.index]
            if motor_st.moving and not move.stopped_by_sensor and self._stop_ext_triggered(move.motor, move.stop_mode):
                move.stopped_by_sensor = True
                self.command(f"STOP {move.index}")
            if not motor_st.moving:
                moved = (motor_st.position - move.start_pos) / move.motor.steps_per_mm
                self._finish_active_move(
                    error=False,
                    error_code=motion_io.ERR_OK,
                    on_sensor=move.stopped_by_sensor,
                    moved_mm=moved,
                )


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
