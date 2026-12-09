"""``io_board`` — the userspace HAL component of one ``[io_board NAME]``.

Loaded by the generated ``machine.hal``::

    loadusr -Wn io-<name> <python> .../backend/common/io_board/component.py \\
        --name <name> --serial /dev/serial/by-id/... \\
        --input door=PA_4:3 --output light=PB_3:0 --motor slot1=PC_2,PB_9,PC_3:1

``--sim`` talks to a simulated board instead of the serial port. The pins
and their meaning: :mod:`io_board.board`.
"""
from __future__ import annotations

import logging
import signal
import sys
import time
from pathlib import Path
from types import FrameType
from typing import Any

# run as a script (loadusr): backend/common on the path for ``io_board``
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from io_board.board import BoardSpec, IoBoard, Transport, default_pins


class SerialTransport:
    """The board's serial port (``pyserial``), one line at a time."""

    def __init__(self, port: str, baud: int) -> None:
        import serial  # pyserial: only needed on the real port

        self._port = serial.Serial(port, baud, timeout=0.02, write_timeout=0.5)
        self._buffer = b""

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def write(self, data: bytes) -> None:
        self._port.write(data)

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def read_line(self, timeout: float) -> str | None:
        deadline = time.monotonic() + timeout
        while b"\n" not in self._buffer:
            if time.monotonic() >= deadline:
                return None
            self._buffer += self._port.read(max(1, self._port.in_waiting))
        raw, self._buffer = self._buffer.split(b"\n", 1)
        return raw.decode("ascii", errors="replace")

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def close(self) -> None:
        self._port.close()


# @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
def _hal_component(spec: BoardSpec) -> Any:
    import hal

    comp = hal.component("io-" + spec.name.replace("_", "-"))
    types = {"bit": hal.HAL_BIT, "s32": hal.HAL_S32, "float": hal.HAL_FLOAT}
    directions = {"in": hal.HAL_IN, "out": hal.HAL_OUT}
    for name, kind, direction in spec.pins():
        comp.newpin(name, types[kind], directions[direction])
    for name, value in default_pins(spec).items():
        if value:
            comp[name] = value
    comp.ready()
    return comp


# @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")
    sim = "--sim" in argv
    spec = BoardSpec.from_args([a for a in argv if a != "--sim"])
    comp = _hal_component(spec)

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def open_transport() -> Transport:
        if sim:
            from io_board.sim import SimulatedNode

            return SimulatedNode()
        return SerialTransport(spec.serial, spec.baud)

    board = IoBoard(spec, comp, open_transport)
    running = True

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def stop(signum: int, frame: FrameType | None) -> None:
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        while running:
            started = time.monotonic()
            board.step()
            time.sleep(max(0.0, spec.period - (time.monotonic() - started)))
    finally:
        board.close()
        comp.exit()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
