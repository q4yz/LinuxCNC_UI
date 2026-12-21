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
from typing import Any

from core import motion_io
from domain_file_services import paths
from mappers.machineconfig import RemoraFirmwarePinMapper
from models.machineconfig.HalFragmentModels import (
    SERVO_THREAD,
    Addf,
    HalFragment,
    PinRequest,
    PinRole,
    RouterMcu,
)

#: The component and the interpreter it runs in (replaced by the C binary in Step 5).
_PYTHON = paths.PROJECT_ROOT / "backend" / "venv" / "bin" / "python"
_COMPONENT = paths.PROJECT_ROOT / "backend" / "common" / "io_board" / "component.py"

#: The board's limits.
MAX_MOTORS = 8
MAX_INPUTS = 16
MAX_OUTPUTS = 8

_INPUT_ROLES = (PinRole.DIGITAL_IN, PinRole.ENDSTOP)
_MOTOR_ROLES = (PinRole.STEP, PinRole.DIR, PinRole.ENABLE)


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
    def route(requests: list[PinRequest], *, mcu: Any) -> HalFragment:
        """One ``loadusr -Wn io-<board>`` line and the HAL nets."""
        if not requests:
            return HalFragment()
        mcu_id = str(mcu.id)
        comp = IoBoardRouterMapper.component_name(mcu_id)
        args: list[str] = []
        loadrt: list[str] = []
        addf: list[Addf] = []
        nets: list[str] = []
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
                nets.append(f"net {request.signal} <= {comp}.{name}.in")
            elif request.role is PinRole.DIGITAL_OUT:
                if name in outputs:
                    raise IoBoardPinError(f"io_board {mcu_id}: output {request.pin.raw} is used twice")
                outputs[name] = f"{name}={_board_pin(request)}:{int(request.pin.invert)}"
                nets.append(f"net {request.signal} => {comp}.{name}.out")
            elif request.role is PinRole.ANALOG_IN:
                if name not in analogs:
                    analogs[name] = f"{name}={_board_pin(request)}"
                nets.append(f"net {request.signal} <= {comp}.analog.{name}")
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
                    motor_name = _motor_name(owner)
                    nets.append(f"net {stop_signal} => {comp}.{motor_name}.stop-ext")

        if has_command_motors:
            # E-stop gate (single source: the existing enable chain).
            nets.append(f"net user-enable-out => {comp}.enable")
            # Link-loss pause: !connected AND halui.program.is-running => halui.program.pause
            # (halui half is wired in webgui_connections.hal).
            loadrt.extend([
                "loadrt or2 names=io-abort-or",
                f"loadrt not names={comp}-disc",
                f"loadrt and2 names={comp}-disc-pause",
            ])
            addf.extend([
                Addf("io-abort-or", SERVO_THREAD, order=1),
                Addf(f"{comp}-disc", SERVO_THREAD, order=1),
                Addf(f"{comp}-disc-pause", SERVO_THREAD, order=2),
            ])
            nets.extend([
                f"net {comp}-connected {comp}.connected => {comp}-disc.in",
                f"net {comp}-disconnected {comp}-disc.out => {comp}-disc-pause.in0",
                # Abort OR-gate: motion ABORT (on_abort.ngc) OR UI stop-all (webgui.io-abort).
                f"net io-abort-motion motion.digital-out-{motion_io.ABORT:02d} => io-abort-or.in0",
                f"net io-abort io-abort-or.out => {comp}.abort",
                # Program command channel (fixed [MOTION_IO] map).
                f"net io-move-start motion.digital-out-{motion_io.MOVE_START:02d} => {comp}.cmd.start",
                f"net io-move-motor motion.analog-out-{motion_io.MOVE_MOTOR:02d} => {comp}.cmd.motor",
                f"net io-move-distance motion.analog-out-{motion_io.MOVE_DISTANCE:02d} => {comp}.cmd.distance",
                f"net io-move-speed motion.analog-out-{motion_io.MOVE_SPEED:02d} => {comp}.cmd.speed",
                f"net io-move-stop motion.analog-out-{motion_io.MOVE_STOP:02d} => {comp}.cmd.stop-mode",
                f"net io-move-done {comp}.cmd.done => motion.digital-in-{motion_io.MOVE_DONE:02d}",
                f"net io-move-error {comp}.cmd.error => motion.digital-in-{motion_io.MOVE_ERROR:02d}",
                f"net io-move-on-sensor {comp}.cmd.on-sensor => motion.digital-in-{motion_io.MOVE_ON_SENSOR:02d}",
                f"net io-move-moved {comp}.cmd.moved => motion.analog-in-{motion_io.MOVE_MOVED:02d}",
                f"net io-move-error-code {comp}.cmd.error-code => motion.analog-in-{motion_io.MOVE_ERROR_CODE:02d}",
                # Feed-assist follow motor selection (fixed [MOTION_IO] map).
                f"net io-follow-motor motion.analog-out-{motion_io.FOLLOW_MOTOR:02d} => {comp}.follow.motor",
            ])

        serial = getattr(mcu, "interface", None) or ""
        baud = getattr(mcu, "baud_rate", None)
        command = [str(_PYTHON), str(_COMPONENT), f"--name={mcu_id}", f"--serial={serial}"]
        if baud:
            command.append(f"--baud={baud}")
        line = " ".join(shlex.quote(part.replace("\\", "/")) for part in [*command, *args])
        return HalFragment(loadrt=loadrt, loadusr=[f"loadusr -Wn {comp} {line}"], addf=addf, nets=nets)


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
