"""Slow USB IO node (``connection: io_board``): one userspace HAL component.

`.agent/component/io_board.md`. The board speaks the Remora node protocol
(Remora-m8p ``AMS_PROTOCOL.md``) over USB serial; the component
``backend/common/io_board/component.py`` owns the port and exports the
board's pins as ``io-<board>.*``. The board is configured from the
component's command line, so this router builds that one ``loadusr``
line from the requests routed to it, plus one ``net`` per digital pin.

Class C: nothing here runs in a realtime thread (no ``addf``), and the
link may drop at any time — the component then reads every input Low.

* ``DIGITAL_IN`` / ``ENDSTOP`` -> an input, ``io-<board>.<pin>.in``.
  ``!`` inverts on the board (the protocol reports the logical level),
  ``^`` / ``~`` pull up / down.
* ``DIGITAL_OUT`` -> an output, ``io-<board>.<pin>.out``; ``!`` inverts.
* ``STEP`` / ``DIR`` / ``ENABLE`` of one owner -> one move-based motor
  ``io-<board>.<owner>.*`` (no ``net``: the owner drives the motor's
  move pins itself). ``!`` on DIR inverts the direction, an enable
  without ``!`` is active high (Klipper's convention).

Anything else (analog, LED, accelerometer) is :class:`IoBoardPinError`.
"""

from __future__ import annotations

import re
import shlex
from typing import Any

from domain_file_services import paths
from mappers.machineconfig import RemoraFirmwarePinMapper
from models.machineconfig.HalFragmentModels import (
    HalFragment,
    PinRequest,
    PinRole,
    RouterMcu,
)

#: The component and the interpreter it runs in (the backend's venv,
#: like the ``webgui`` component in ``custom.hal``).
_PYTHON = paths.PROJECT_ROOT / "backend" / "venv" / "bin" / "python"
_COMPONENT = paths.PROJECT_ROOT / "backend" / "common" / "io_board" / "component.py"

#: The board's limits (``io_board.protocol``; kept here so the HAL
#: compiler does not import the component's package).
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
        """One ``loadusr -Wn io-<board>`` line and a ``net`` per digital pin."""
        if not requests:
            return HalFragment()
        mcu_id = str(mcu.id)
        comp = IoBoardRouterMapper.component_name(mcu_id)
        args: list[str] = []
        nets: list[str] = []
        inputs: dict[str, str] = {}
        outputs: dict[str, str] = {}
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
            else:
                raise IoBoardPinError(
                    f"io_board {mcu_id}: {request.owner} asks for a {request.role.value} pin "
                    f"({request.pin.raw}) — the board has digital inputs, outputs and motors only"
                )
        for kind, items, limit in (("inputs", inputs, MAX_INPUTS), ("outputs", outputs, MAX_OUTPUTS),
                                   ("motors", motors, MAX_MOTORS)):
            if len(items) > limit:
                raise IoBoardPinError(f"io_board {mcu_id}: {len(items)} {kind}, the board has at most {limit}")
        args += [f"--input={text}" for text in inputs.values()]
        args += [f"--output={text}" for text in outputs.values()]
        args += [f"--motor={_motor(mcu_id, owner, pins)}" for owner, pins in motors.items()]
        serial = getattr(mcu, "interface", None) or ""
        baud = getattr(mcu, "baud_rate", None)
        command = [str(_PYTHON), str(_COMPONENT), f"--name={mcu_id}", f"--serial={serial}"]
        if baud:
            command.append(f"--baud={baud}")
        line = " ".join(shlex.quote(part.replace("\\", "/")) for part in [*command, *args])
        return HalFragment(loadusr=[f"loadusr -Wn {comp} {line}"], nets=nets)


# @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
def _pin_name(request: PinRequest) -> str:
    """The HAL name of a board pin: its id in lower case (``pb4``)."""
    name = re.sub(r"[^a-z0-9-]", "-", request.pin.pin_id.lower())
    if not name:
        raise IoBoardPinError(f"io_board: empty pin in {request.pin.raw!r}")
    return name


# @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
def _board_pin(request: PinRequest) -> str:
    """The protocol's spelling, as in ``config.txt``: ``PB_4``."""
    return RemoraFirmwarePinMapper.to_firmware_pin(request.pin.pin_id.upper())


# @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
def _motor(mcu_id: str, owner: str, pins: dict[PinRole, PinRequest]) -> str:
    """``owner=STEP,DIR,ENABLE:flags`` (``-``: no enable pin)."""
    if PinRole.STEP not in pins or PinRole.DIR not in pins:
        raise IoBoardPinError(f"io_board {mcu_id}: motor {owner} needs a step and a dir pin")
    enable = pins.get(PinRole.ENABLE)
    flags = int(pins[PinRole.DIR].pin.invert) | (0 if enable is None or enable.pin.invert else 2)
    name = re.sub(r"[^a-z0-9-]", "-", owner.lower())
    step, direction = _board_pin(pins[PinRole.STEP]), _board_pin(pins[PinRole.DIR])
    return f"{name}={step},{direction},{_board_pin(enable) if enable else '-'}:{flags}"


__all__ = ["MAX_INPUTS", "MAX_MOTORS", "MAX_OUTPUTS", "IoBoardPinError", "IoBoardRouterMapper"]
