"""Compare HAL nets by what they connect, not by how the lines are split.

``"net a b.out => c.in" in wires(x)`` is true when signal ``a`` has the
writer ``b.out`` and the reader ``c.in``, whatever else is on it. ``x``: a
HAL text, an assembled :class:`HalFragment`, or a mapper's one (its nets are
in the test's netlist, see ``conftest.py``).
"""
from __future__ import annotations

from collections.abc import Callable
from typing import ParamSpec

from models.machineconfig.HalFragmentModels import HalFragment
from services.halcompiler.netlist import current_netlist, new_netlist

P = ParamSpec("P")


def _parse(line: str) -> tuple[str, set[str], set[str]]:
    words = [w for w in line.split() if w != "<="]
    split = words.index("=>") if "=>" in words else len(words)
    return words[1], set(words[2:split]), set(words[split + 1:])


class Wires(list[str]):
    """The ``net`` lines, one per signal."""

    def __contains__(self, line: object) -> bool:
        name, writers, readers = _parse(str(line))
        nets = [_parse(net) for net in self if net.split()[1] == name]
        return bool(nets) and writers <= set().union(*(n[1] for n in nets)) and readers <= set().union(*(n[2] for n in nets))


def wires(source: str | list[str] | HalFragment | None = None) -> Wires:
    if isinstance(source, str):
        lines = source.splitlines()
    elif isinstance(source, list):
        lines = source
    elif source is not None and source.nets:
        lines = source.nets
    else:
        lines = current_netlist().resolve().nets
    return Wires(line.strip() for line in lines if line.strip().startswith("net "))


def mapped(mapper: Callable[P, HalFragment], *args: P.args, **kwargs: P.kwargs) -> HalFragment:
    """One mapper's fragment, its nets included, in a netlist of its own."""
    with new_netlist() as netlist:
        fragment = mapper(*args, **kwargs)
        gates = netlist.resolve()
    fragment.extend(gates)
    return fragment


def connected(mapper: Callable[P, None], *args: P.args, **kwargs: P.kwargs) -> list[str]:
    """The lines one UI mapper adds to ``webgui_connections.hal``."""
    with new_netlist() as netlist:
        mapper(*args, **kwargs)
        return netlist.lines()
