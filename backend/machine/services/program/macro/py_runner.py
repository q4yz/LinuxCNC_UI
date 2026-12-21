"""Runs one Python macro (``macros/<name>.py``) in its own process.

Started by ``services.program.PythonMacroService`` as
``python -I py_runner.py <file>``; only the standard library, nothing of
the backend. The macro defines ``run(m)``; every ``m.…`` call is a JSON
line on stdout (``{"id": n, "call": ..., "args": [...]}``) answered on
stdin (``{"id": n, "result": ...}`` or ``{"id": n, "error": "..."}``) —
the backend does the work (MDI, HAL, heaters). ``print()`` goes to the
console. The last line is ``{"done": true}`` or ``{"done": true,
"error": "<traceback>"}``.

The process can be killed at any time (Stop, E-stop): that is why a
macro runs here and not in a thread of the backend.
"""
from __future__ import annotations

import io
import json
import sys
import time
import traceback
from typing import Any, Callable


class MacroError(RuntimeError):
    """The backend refused or failed a call (the message says why)."""


class _Link:
    def __init__(self, out: Any, inp: Any) -> None:
        self._out, self._in, self._ids = out, inp, 0

    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def call(self, name: str, *args: Any) -> Any:
        self._ids += 1
        self._out.write(json.dumps({"id": self._ids, "call": name, "args": list(args)}) + "\n")
        self._out.flush()
        line = self._in.readline()
        if not line:
            raise SystemExit("backend gone")
        reply = json.loads(line)
        if "error" in reply:
            raise MacroError(reply["error"])
        return reply.get("result")

    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def send(self, message: dict[str, Any]) -> None:
        self._out.write(json.dumps(message) + "\n")
        self._out.flush()


class Hal:
    def __init__(self, link: _Link) -> None:
        self._link = link

    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def get(self, pin: str) -> Any:
        """A HAL pin or signal's value (``webgui.<id>``, ``motion.in-position``, ...)."""
        return self._link.call("hal_get", pin)

    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def set(self, pin: str, value: Any) -> None:
        """Set a pin nothing else drives: the UI's ``webgui.*`` pins, an
        unconnected input, or a signal without a writer."""
        self._link.call("hal_set", pin, value)


class Ams:
    """The filament unit (``[ams]`` or ``[ace]``): ``m.ams``. The same
    operations as the M-codes M641 - M644 and the console's ``ACE_*``, in
    the backend — so the E-stop stops them (a call during E-stop raises
    :class:`MacroError`). Lengths in mm, speeds in mm/s."""

    def __init__(self, link: _Link) -> None:
        self._link = link

    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def load(self, slot: int) -> None:
        """Feed ``slot`` to the toolhead sensor, then feed assist / the buffer (M642)."""
        self._link.call("ams_op", "load", int(slot))

    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def unload(self) -> None:
        """Wind the loaded slot back (M641); cut or pull the filament out of the extruder first."""
        self._link.call("ams_op", "unload", -1)

    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def change(self, slot: int) -> None:
        """Unload the loaded slot and load ``slot`` (the backend half of M640, no motion)."""
        self._link.call("ams_op", "change", int(slot))

    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def feed_to_sensor(self, slot: int) -> None:
        """Feed ``slot`` until the toolhead sensor triggers; not marked loaded (M643)."""
        self._link.call("ams_op", "feed_to_sensor", int(slot))

    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def buffer(self, on: bool = True) -> None:
        """Feed assist / the buffer for the loaded slot on or off (M644)."""
        self._link.call("ams_op", "assist", 1 if on else 0)

    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def feed(self, slot: int, length: float, speed: float = 25.0) -> None:
        """Move ``slot``'s filament ``length`` mm forward (returns when started)."""
        self._link.call("ams_move", int(slot), float(length), float(speed))

    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def retract(self, slot: int, length: float, speed: float = 25.0) -> None:
        """Wind ``slot``'s filament ``length`` mm back (returns when started)."""
        self._link.call("ams_move", int(slot), -float(length), float(speed))

    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def state(self) -> dict[str, Any]:
        """The card's state: ``current_slot``, ``slots``, ``status``, ``enabled``, ``buffer``, ..."""
        return self._link.call("ams_state")

    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def current(self) -> int:
        """The loaded slot (-1 none, -2 unknown)."""
        return int(self.state().get("current_slot", -1))

    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def wait_idle(self, timeout: float = 120.0) -> None:
        """Wait until the unit's move has ended."""
        deadline = time.monotonic() + timeout
        while self.state().get("status") == "busy":
            if time.monotonic() >= deadline:
                raise MacroError(f"the unit still moves after {timeout:g} s")
            time.sleep(0.1)


class Machine:
    """What a macro can do: ``run(m)`` gets one of these."""

    def __init__(self, link: _Link, args: list[Any]) -> None:
        self._link = link
        self.hal = Hal(link)
        #: the filament unit (``[ams]`` / ``[ace]``)
        self.ams = Ams(link)
        #: Numbers the macro was started with (a macro button, the console).
        self.args = args

    # -- talking ---------------------------------------------------------- #
    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def console(self, text: Any, level: str = "info") -> None:
        """A line in the UI's console (``level``: info, warning, error)."""
        self._link.call("console", str(text), level)

    # -- the machine ------------------------------------------------------- #
    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def mdi(self, command: str, timeout: float = 600.0) -> None:
        """Run one MDI line (G-code, or the UI's own: G28, SET_LED, ACE_*, ...)
        and wait until it finished. Needs the machine ON."""
        self._link.call("mdi", command, timeout)

    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def state(self) -> dict[str, Any]:
        """E-stop, on, homed axes, position, program state, temperatures."""
        return self._link.call("state")

    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def temp(self, sensor: str) -> float | None:
        """A heater / sensor's temperature (°C), by id (``extruder``, ``heater_bed``, ...)."""
        reading = (self.state().get("temperatures") or {}).get(sensor) or {}
        return reading.get("actual")

    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def heater(self, heater: str, target: float) -> None:
        """A heater's target (°C); 0 turns it off."""
        self._link.call("heater", heater, float(target))

    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def sensor(self, name: str) -> bool | None:
        """An ``[input_pin]`` (a filament sensor, ...) by name; None: unreadable."""
        return self._link.call("sensor", name)

    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def pause(self, message: str = "") -> None:
        """Pause the running print (Resume goes on); ``message`` on the console."""
        self._link.call("pause", str(message))

    # -- waiting ------------------------------------------------------------ #
    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    @staticmethod
    def sleep(seconds: float) -> None:
        time.sleep(seconds)

    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def wait_until(self, condition: Callable[[], bool], timeout: float = 60.0, poll: float = 0.2) -> None:
        """Wait until ``condition()`` is true; :class:`MacroError` after ``timeout`` s."""
        deadline = time.monotonic() + timeout
        while not condition():
            if time.monotonic() >= deadline:
                raise MacroError(f"timed out after {timeout:g} s")
            time.sleep(poll)

    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def wait_pin(self, pin: str, value: Any = True, timeout: float = 60.0, poll: float = 0.05) -> None:
        """Wait until HAL ``pin`` equals ``value``."""
        self.wait_until(lambda: self.hal.get(pin) == value, timeout, poll)

    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def wait_sensor(self, name: str, value: bool = True, timeout: float = 60.0, poll: float = 0.05) -> None:
        """Wait until the ``[input_pin]`` ``name`` reads ``value``."""
        self.wait_until(lambda: self.sensor(name) == value, timeout, poll)


class _Console(io.TextIOBase):
    """``print()`` in a macro -> console lines."""

    def __init__(self, link: _Link) -> None:
        self._link, self._buf = link, ""

    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def write(self, text: str) -> int:
        self._buf += text
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            if line.strip():
                self._link.call("console", line, "info")
        return len(text)

    # @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
    def flush(self) -> None:
        if self._buf.strip():
            self._link.call("console", self._buf, "info")
        self._buf = ""


# @intent:INT-0068 Macros run off the event loop; Python macros run isolated in their own process
def main(argv: list[str]) -> int:
    path, args = argv[1], [float(a) for a in argv[2:]]
    link = _Link(sys.stdout, sys.stdin)
    console = _Console(link)
    sys.stdout = console  # print() -> the console; the protocol keeps the real stdout
    try:
        source = open(path, encoding="utf-8").read()
        scope: dict[str, Any] = {"__name__": "__macro__", "__file__": path, "MacroError": MacroError}
        exec(compile(source, path, "exec"), scope)  # noqa: S102 - the macro is the operator's own code
        run = scope.get("run")
        if not callable(run):
            raise MacroError("the macro has no run(m) function")
        run(Machine(link, args))
        console.flush()
        link.send({"done": True})
        return 0
    except BaseException:  # noqa: BLE001 - every failure is reported
        try:
            console.flush()
        except BaseException:  # noqa: BLE001
            pass
        link.send({"done": True, "error": traceback.format_exc(limit=8)})
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
