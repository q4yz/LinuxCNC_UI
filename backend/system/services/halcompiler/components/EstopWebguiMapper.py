"""The E-stop's UI trigger -> `webgui_connections.hal`."""

from __future__ import annotations
from ..netlist import get_signal, section


class EstopWebguiMapper:
    """`net` line binding `webgui.estop` onto `halui.estop.activate`."""

    # @intent:INT-0306 The E-stop's UI trigger -> webgui_connections.hal
    @staticmethod
    def connect() -> None:
        section("# Estop")
        get_signal("estop-activate").write("webgui.estop").read("halui.estop.activate")


__all__ = ["EstopWebguiMapper"]
