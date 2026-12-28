"""Slow USB IO node (``connection: io_board``): one userspace HAL component.

`.agent/component/io_board.md`. The component owns the serial port and exports
the board's pins as ``io-<board>.*``.

Class C: nothing here runs in a realtime thread (no ``addf`` for the board
itself), and the link may drop at any time — the component then reads every
input Low.

* ``DIGITAL_IN`` / ``ENDSTOP`` -> an input, ``io-<board>.<pin>.in``.
  ``!`` inverts on the board (the protocol reports the logical level),
  ``^`` / ``~`` pull up / down.
* ``DIGITAL_OUT`` -> an output, ``io-<board>.<pin>.out``; ``!`` inverts.
* ``STEP`` / ``DIR`` / ``ENABLE`` of one owner -> one move-based motor
  ``io-<board>.<owner>.*``. ``!`` on DIR inverts the direction, an enable
  without ``!`` is active high (Klipper's convention). When the ``STEP``
  request carries ``motor=(motor_id, steps_per_mm, accel, stop_signal)``,
  the router also wires the fixed ``[MOTION_IO]`` command channel, E-stop
  gate (``user-enable-out``), abort OR-gate (``io-abort``), and per-motor
  ``stop-ext`` signal.

Anything else (analog, LED, accelerometer) is :class:`IoBoardPinError`.
"""

from __future__ import annotations

import re
import shlex
from typing import Any, Mapping

from core import motion_io
from mappers.machineconfig import RemoraFirmwarePinMapper
from models.machineconfig.HalFragmentModels import HalFragment, PinRequest, PinRole, RouterMcu
from ..netlist import get_signal
from ..signals import IO_ABORT, IO_ALL_DONE, IO_ANY_DONE, IO_ERROR, IO_ERROR_CODE, IO_MOVED, IO_ON_SENSOR

#: Compiled C userspace HAL component (Remora-m8p LinuxCNC/Components/IoBoard/io-board.c,
#: installed to /usr/local/bin/io-board by scripts/install_hal_components.sh).
_BINARY = "io-board"

#: The board's limits.
MAX_MOTORS = 8
MAX_INPUTS = 16
MAX_OUTPUTS = 8

_INPUT_ROLES = (PinRole.DIGITAL_IN, PinRole.ENDSTOP)
_MOTOR_ROLES = (PinRole.STEP, PinRole.DIR, PinRole.ENABLE)


#: ``cmd.<pin>`` -> the motion pin it reports on (fixed [MOTION_IO] map).
_RESULTS = {
    "done": f"motion.digital-in-{motion_io.MOVE_DONE:02d}",
    "error": f"motion.digital-in-{motion_io.MOVE_ERROR:02d}",
    "on-sensor": f"motion.digital-in-{motion_io.MOVE_ON_SENSOR:02d}",
    "moved": f"motion.analog-in-{motion_io.MOVE_MOVED:02d}",
    "error-code": f"motion.analog-in-{motion_io.MOVE_ERROR_CODE:02d}",
}


class IoBoardPinError(ValueError):
    """A request an io_board cannot carry (role, limit, missing motor pin)."""


class IoBoardRouterMapper:
    """``connection: io_board`` — the ``loadusr`` line and the nets."""

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    @staticmethod
    def base_fragment(target: RouterMcu) -> HalFragment:
        """Nothing without pins: the load line needs the pin list, so
        :meth:`route` emits it (a board with no pins is not started)."""
        return HalFragment()

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    @staticmethod
    def component_name(mcu_id: str) -> str:
        """``io-<board>``: no dots, so HAL pin prefixes split cleanly."""
        return f"io-{mcu_id.replace('_', '-')}"

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    @staticmethod
    def command_motors(requests_by_board: Mapping[str, list[PinRequest]]) -> dict[str, list[int]]:
        """Board -> the numbers of its motors on the ``[MOTION_IO]`` command
        channel; boards without one are left out."""
        numbers = {
            board: [request.motor[0] for request in requests if request.role is PinRole.STEP and request.motor]
            for board, requests in requests_by_board.items()
        }
        return {board: motors for board, motors in numbers.items() if motors}

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    @staticmethod
    def route(requests: list[PinRequest], *, mcu: Any, boards: Mapping[str, list[int]] | None = None) -> HalFragment:
        """One ``loadusr -Wn io-<board>`` line and the HAL nets. ``boards``:
        :meth:`command_motors` of the machine (several boards share the one
        command channel, :meth:`_program_channel`)."""
        if not requests:
            return HalFragment()
        mcu_id = str(mcu.id)
        comp = IoBoardRouterMapper.component_name(mcu_id)
        args: list[str] = []
        fragment = HalFragment()
        inputs: dict[str, str] = {}
        outputs: dict[str, str] = {}
        analogs: dict[str, str] = {}
        motors: dict[str, dict[PinRole, PinRequest]] = {}
        for request in requests:
            if request.role in _MOTOR_ROLES:
                pins = motors.setdefault(request.owner, {})
                if request.role in pins:
                    raise IoBoardPinError(f"io_board {mcu_id}: {request.owner} has two {request.role.value} pins")
                pins[request.role] = request
                continue
            name = _pin_name(request)
            if request.role in _INPUT_ROLES:
                flags = int(request.pin.invert) | (1 << 1 if request.pin.pullup else 0) | (2 << 1 if request.pin.pulldown else 0)
                if name not in inputs:
                    inputs[name] = f"{name}={_board_pin(request)}:{flags}"
                get_signal(request.signal).write(f"{comp}.{name}.in")
            elif request.role is PinRole.DIGITAL_OUT:
                if name in outputs:
                    raise IoBoardPinError(f"io_board {mcu_id}: output {request.pin.raw} is used twice")
                outputs[name] = f"{name}={_board_pin(request)}:{int(request.pin.invert)}"
                get_signal(request.signal).read(f"{comp}.{name}.out")
            elif request.role is PinRole.ANALOG_IN:
                if name not in analogs:
                    analogs[name] = f"{name}={_board_pin(request)}"
                get_signal(request.signal).write(f"{comp}.analog.{name}")
            else:
                raise IoBoardPinError(
                    f"io_board {mcu_id}: {request.owner} asks for a {request.role.value} pin "
                    f"({request.pin.raw}) — the board has digital inputs, outputs, analog inputs and motors only"
                )
        for kind, items, limit in (("inputs", inputs, MAX_INPUTS), ("outputs", outputs, MAX_OUTPUTS),
                                   ("motors", motors, MAX_MOTORS)):
            if len(items) > limit:
                raise IoBoardPinError(f"io_board {mcu_id}: {len(items)} {kind}, the board has at most {limit}")
        args += [f"--input={text}" for text in inputs.values()]
        args += [f"--output={text}" for text in outputs.values()]
        args += [f"--analog={text}" for text in analogs.values()]
        has_command_motors = False
        for owner, pins in motors.items():
            args.append(f"--motor={_motor(mcu_id, owner, pins)}")
            meta = pins[PinRole.STEP].motor
            if meta is not None:
                has_command_motors = True
                _, _, _, stop_signal = meta
                if stop_signal:
                    get_signal(stop_signal).read(f"{comp}.{_motor_name(owner)}.stop-ext")

        if has_command_motors:
            IoBoardRouterMapper._program_channel(fragment, comp)
        others = [n for board, numbers in (boards or {}).items() if board != mcu_id for n in numbers]
        if has_command_motors and others:
            # Every board acknowledges every command; one of them says
            # so when nobody has the motor.
            first = next(iter(boards or {})) == mcu_id
            args.append(f"--others={','.join(map(str, others)) if first else 'all'}")
            if first:
                _joined_done(fragment)
        elif has_command_motors:
            get_signal("io-move-done").write(f"{comp}.cmd.done").read(_RESULTS["done"])

        serial = getattr(mcu, "interface", None) or ""
        baud = getattr(mcu, "baud_rate", None)
        command = [_BINARY, f"--name={mcu_id}", f"--serial={serial}"]
        if baud:
            command.append(f"--baud={baud}")
        line = " ".join(shlex.quote(part.replace("\\", "/")) for part in [*command, *args])
        fragment.loadusr.append(f"loadusr -Wn {comp} {line}")
        return fragment

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    @staticmethod
    def _program_channel(fragment: HalFragment, comp: str) -> None:
        """The machine's one command channel to board ``comp``. Several boards
        share it: the board without the motor answers "no error, moved 0", so
        OR and sum (:mod:`..signals`) give the owner's result."""
        # E-stop gate (single source: the existing enable chain).
        get_signal("user-enable-out").read(f"{comp}.enable")
        # Link-loss pause: !connected AND halui.program.is-running => halui.program.pause
        # (halui half is wired in webgui_connections.hal).
        fragment.load("not", f"{comp}-disc", order=1)
        fragment.load("and2", f"{comp}-disc-pause", order=2)
        get_signal(f"{comp}-connected").write(f"{comp}.connected").read(f"{comp}-disc.in")
        get_signal(f"{comp}-disconnected").write(f"{comp}-disc.out").read(f"{comp}-disc-pause.in0")
        # motion ABORT (on_abort.ngc) OR UI stop-all (webgui.io-abort, in webgui_connections.hal).
        IO_ABORT.write(
            get_signal("io-abort-motion").write(f"motion.digital-out-{motion_io.ABORT:02d}"),
            get_signal("webgui-io-abort"),
        ).read(f"{comp}.abort")
        # Program command channel (fixed [MOTION_IO] map).
        get_signal("io-move-start").write(f"motion.digital-out-{motion_io.MOVE_START:02d}").read(f"{comp}.cmd.start")
        for name, number, pin in (
            ("io-move-motor", motion_io.MOVE_MOTOR, "cmd.motor"),
            ("io-move-distance", motion_io.MOVE_DISTANCE, "cmd.distance"),
            ("io-move-speed", motion_io.MOVE_SPEED, "cmd.speed"),
            ("io-move-stop", motion_io.MOVE_STOP, "cmd.stop-mode"),
            # Feed-assist follow motor selection.
            ("io-follow-motor", motion_io.FOLLOW_MOTOR, "follow.motor"),
        ):
            get_signal(name).write(f"motion.analog-out-{number:02d}").read(f"{comp}.{pin}")
        for signal, pin in ((IO_ERROR, "error"), (IO_ON_SENSOR, "on-sensor"), (IO_MOVED, "moved"),
                            (IO_ERROR_CODE, "error-code")):
            signal.write(f"{comp}.cmd.{pin}").read(_RESULTS[pin])
        IO_ALL_DONE.write(f"{comp}.cmd.done")
        IO_ANY_DONE.write(f"{comp}.cmd.done")


# @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
def _joined_done(fragment: HalFragment) -> None:
    """Several boards: ``done`` falls when every board has seen the start and
    rises when every board is done (a flipflop between the two): no board
    misses a command."""
    fragment.load("not", "io-none-done", order=2)
    fragment.load("flipflop", "io-done", order=2)
    IO_ALL_DONE.read("io-done.set")
    IO_ANY_DONE.read("io-none-done.in")
    get_signal("io-none-done-out").write("io-none-done.out").read("io-done.reset")
    get_signal("io-move-done").write("io-done.out").read(_RESULTS["done"])


# @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
def _pin_name(request: PinRequest) -> str:
    """The HAL name of a board pin: its id in lower case (``pb4``)."""
    name = re.sub(r"[^a-z0-9-]", "-", request.pin.pin_id.lower())
    if not name:
        raise IoBoardPinError(f"io_board: empty pin in {request.pin.raw!r}")
    return name


# @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
def _motor_name(owner: str) -> str:
    return re.sub(r"[^a-z0-9-]", "-", owner.lower())


# @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
def _board_pin(request: PinRequest) -> str:
    """The protocol's spelling, as in ``config.txt``: ``PB_4``."""
    return RemoraFirmwarePinMapper.to_firmware_pin(request.pin.pin_id.upper())


# @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
def _motor(mcu_id: str, owner: str, pins: dict[PinRole, PinRequest]) -> str:
    """``owner=STEP,DIR,ENABLE:flags[:id:steps_per_mm:accel]`` (``-``: no enable pin)."""
    if PinRole.STEP not in pins or PinRole.DIR not in pins:
        raise IoBoardPinError(f"io_board {mcu_id}: motor {owner} needs a step and a dir pin")
    enable = pins.get(PinRole.ENABLE)
    flags = int(pins[PinRole.DIR].pin.invert) | (0 if enable is None or enable.pin.invert else 2)
    name = _motor_name(owner)
    step, direction = _board_pin(pins[PinRole.STEP]), _board_pin(pins[PinRole.DIR])
    base = f"{name}={step},{direction},{_board_pin(enable) if enable else '-'}:{flags}"
    meta = pins[PinRole.STEP].motor
    if meta is not None:
        motor_id, steps_per_mm, accel, _ = meta
        return f"{base}:{motor_id}:{steps_per_mm:g}:{accel:g}"
    return base


__all__ = ["MAX_INPUTS", "MAX_MOTORS", "MAX_OUTPUTS", "IoBoardPinError", "IoBoardRouterMapper"]
