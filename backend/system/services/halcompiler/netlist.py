"""The signals of one HAL file while it is compiled.

A mapper never writes a ``net`` line. It asks for a signal by name and
says which pin writes it and which pins read it::

    get_signal("bed-mesh-x").write("axis.x.pos-cmd").read("bed-mesh.x")

``get_signal`` always works: the first call with a name creates the
signal, every later one returns the same. A HAL signal has one writer
(:attr:`Logic.SINGLE`); the few that several components may write to are
listed in :mod:`.signals`, and :meth:`Netlist.resolve` builds their gate.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from enum import Enum

from models.machineconfig.HalFragmentModels import HalFragment


class Logic(Enum):
    """How several writers of one signal become one value: the two-input
    HAL component that joins them."""

    SINGLE = ""
    AND = "and2"
    OR = "or2"
    SUM = "sum2"


@dataclass(frozen=True)
class SignalDef:
    """An entry of :mod:`.signals`. It holds no writers itself:
    ``ESTOP_FAULTS.write(x)`` is ``get_signal("estop-fault-any").write(x)``.

    ``gate`` names the joining component (a second one is ``<gate>-2``);
    ``order`` is its place in the servo thread (:class:`Addf`).
    """

    name: str
    logic: Logic
    gate: str
    order: float = 1

    def __post_init__(self) -> None:
        _DEFINED[self.name] = self

    # @intent:INT-0115 Mappers connect signals of a per-compile netlist; only listed signals take several writers
    def write(self, *writers: str | Signal) -> Signal:
        return get_signal(self.name).write(*writers)

    # @intent:INT-0115 Mappers connect signals of a per-compile netlist; only listed signals take several writers
    def read(self, *pins: str) -> Signal:
        return get_signal(self.name).read(*pins)


_DEFINED: dict[str, SignalDef] = {}


@dataclass(eq=False)
class Signal:
    """One HAL signal: the pins (or, for a listed one, signals) that write
    it and the pins that read it."""

    netlist: Netlist
    name: str
    section: int
    writers: list[str | Signal] = field(default_factory=list)
    readers: list[str] = field(default_factory=list)

    # @intent:INT-0115 Mappers connect signals of a per-compile netlist; only listed signals take several writers
    def write(self, *writers: str | Signal) -> Signal:
        """Add writers. An output pin sits on one signal only: when another
        signal already carries it, this one becomes that signal."""
        for writer in writers:
            carrier = self.netlist.carrier(writer) if self.name not in _DEFINED else None
            if carrier is not None and carrier is not self:
                return self.netlist.join(self, carrier)
            if writer not in self.writers:
                self.writers.append(writer)
        return self

    # @intent:INT-0115 Mappers connect signals of a per-compile netlist; only listed signals take several writers
    def read(self, *pins: str) -> Signal:
        self.readers += [pin for pin in dict.fromkeys(pins) if pin not in self.readers]
        return self

    # @intent:INT-0115 Mappers connect signals of a per-compile netlist; only listed signals take several writers
    def line(self) -> str:
        """``net <signal> <writer> => <readers>``. Without a writer here it
        is still written: the writer may be in the other HAL file."""
        return " ".join(["net", self.name, *map(str, self.writers), *(["=>", *self.readers] if self.readers else [])])


class Netlist:
    """Every signal of one HAL file, in the order they were first named."""

    def __init__(self) -> None:
        self._signals: dict[str, Signal] = {}
        #: Joined signals: the name that went away -> the signal that stayed.
        self._joined: dict[str, Signal] = {}
        self._sections: list[tuple[str, ...]] = [()]

    # @intent:INT-0115 Mappers connect signals of a per-compile netlist; only listed signals take several writers
    def signal(self, name: str) -> Signal:
        while name in self._joined:
            name = self._joined[name].name
        return self._signals.setdefault(name, Signal(self, name, len(self._sections) - 1))

    # @intent:INT-0115 Mappers connect signals of a per-compile netlist; only listed signals take several writers
    def section(self, *lines: str) -> None:
        """Start a part of the file: ``lines`` (comments, ``setp``), then
        the signals first named after this call."""
        self._sections.append(lines)

    # @intent:INT-0115 Mappers connect signals of a per-compile netlist; only listed signals take several writers
    def carrier(self, pin: str | Signal) -> Signal | None:
        """The one-writer signal ``pin`` writes."""
        return next((s for s in self._signals.values() if pin in s.writers and s.name not in _DEFINED), None)

    # @intent:INT-0115 Mappers connect signals of a per-compile netlist; only listed signals take several writers
    def join(self, signal: Signal, into: Signal) -> Signal:
        """Make ``signal`` the same signal as ``into``."""
        if signal is not into:
            self._joined[signal.name] = into
            del self._signals[signal.name]
            into.writers += [w for w in signal.writers if w not in into.writers]
            into.read(*signal.readers)
        return into

    # @intent:INT-0115 Mappers connect signals of a per-compile netlist; only listed signals take several writers
    def insert_after(self, writer: str, suffix: str, pin_in: str, pin_out: str) -> None:
        """Put a component behind output pin ``writer``: it reads the
        signal, its output feeds everything that read it (``<name><suffix>``)."""
        signal = self.carrier(writer)
        if signal is None or not signal.readers:
            raise ValueError(f"no net from {writer} to put {pin_in} in")
        readers, signal.readers = signal.readers, [pin_in]
        self.signal(signal.name + suffix).write(pin_out).read(*readers)

    # @intent:INT-0115 Mappers connect signals of a per-compile netlist; only listed signals take several writers
    def insert_before(self, reader: str, suffix: str, pin_in: str, pin_out: str) -> None:
        """Put a component in front of input pin ``reader``: it takes over
        the signal's writer (``<name><suffix>``) and writes the signal."""
        signal = next((s for s in self._signals.values() if reader in s.readers and s.writers), None)
        if signal is None:
            raise ValueError(f"no net to {reader} to put {pin_in} in")
        writers, signal.writers = signal.writers, [pin_out]
        self.signal(signal.name + suffix).write(*writers).read(pin_in)

    # @intent:INT-0115 Mappers connect signals of a per-compile netlist; only listed signals take several writers
    def resolve(self) -> HalFragment:
        """The ``net`` lines, plus the gates of the listed signals: no
        writer = no signal, one = a direct net, several = a gate chain."""
        gates = HalFragment()
        for name in [n for n in self._signals if n in _DEFINED]:
            signal = self._signals[name]
            # The signals behind the writers; a pin nothing else reads has none.
            signal.writers = list(dict.fromkeys(
                self.signal(w.name) if isinstance(w, Signal) else self.carrier(w) or w for w in signal.writers))
            if not signal.writers:
                del self._signals[name]
            elif len(signal.writers) > 1:
                self._build_gates(gates, signal, _DEFINED[name])
            elif isinstance(signal.writers[0], Signal):
                source, signal.writers = signal.writers[0], []
                self.join(signal, source)
        self._check()
        gates.nets = self.lines()
        return gates

    # @intent:INT-0115 Mappers connect signals of a per-compile netlist; only listed signals take several writers
    def _build_gates(self, gates: HalFragment, signal: Signal, definition: SignalDef) -> None:
        sources = [w if isinstance(w, Signal) else self.signal(w.replace(".", "-")).write(w) for w in signal.writers]
        previous = sources[0]
        for k, source in enumerate(sources[1:], start=1):
            gate = definition.gate if k == 1 else f"{definition.gate}-{k}"
            gates.load(definition.logic.value, gate, definition.order)
            previous.read(f"{gate}.in0")
            source.read(f"{gate}.in1")
            previous = signal if source is sources[-1] else self.signal(f"{definition.gate}-out-{k}")
            previous.writers = [f"{gate}.out"]

    # @intent:INT-0115 Mappers connect signals of a per-compile netlist; only listed signals take several writers
    def _check(self) -> None:
        """LinuxCNC refuses a signal with two writers and a pin on two
        signals; say here which ones."""
        carriers: dict[str, str] = {}
        for signal in self._signals.values():
            if len(signal.writers) > 1:
                raise ValueError(f"HAL signal {signal.name!r} has more than one writer: {', '.join(map(str, signal.writers))}")
            for pin in [*map(str, signal.writers), *signal.readers]:
                if carriers.setdefault(pin, signal.name) != signal.name:
                    raise ValueError(f"HAL pin {pin!r} is on two signals: {carriers[pin]!r} and {signal.name!r}")

    # @intent:INT-0115 Mappers connect signals of a per-compile netlist; only listed signals take several writers
    def lines(self) -> list[str]:
        lines: list[str] = []
        for number, heading in enumerate(self._sections):
            nets = [s.line() for s in self._signals.values() if s.section == number and (s.writers or s.readers)]
            lines += [*heading, *nets, *([""] if heading else [])]
        return lines


_current: ContextVar[Netlist] = ContextVar("hal_netlist")


# @intent:INT-0115 Mappers connect signals of a per-compile netlist; only listed signals take several writers
@contextmanager
def new_netlist() -> Iterator[Netlist]:
    """An empty netlist for one HAL file; :func:`get_signal` works inside."""
    token = _current.set(Netlist())
    try:
        yield _current.get()
    finally:
        _current.reset(token)


# @intent:INT-0115 Mappers connect signals of a per-compile netlist; only listed signals take several writers
def current_netlist() -> Netlist:
    return _current.get()


# @intent:INT-0115 Mappers connect signals of a per-compile netlist; only listed signals take several writers
def section(*lines: str) -> None:
    """:meth:`Netlist.section` of the HAL file being compiled."""
    _current.get().section(*lines)


# @intent:INT-0115 Mappers connect signals of a per-compile netlist; only listed signals take several writers
def get_signal(name: str) -> Signal:
    """The signal ``name`` of the HAL file being compiled; created on first use."""
    return _current.get().signal(name)


__all__ = ["Logic", "Netlist", "Signal", "SignalDef", "current_netlist", "get_signal", "new_netlist", "section"]
