"""A `kind: "part"` fan's UI trigger -> `webgui_connections.hal`."""

from __future__ import annotations

from models.machineconfig.HardwareJsonModels import Fan
from ..netlist import get_signal, section


class FanWebguiMapper:
    """`net` line binding one `kind: "part"` fan onto `webgui.<id>`."""

    # @intent:INT-0310 A kind: "part" fan's UI trigger -> webgui_connections.hal
    @staticmethod
    def connect(fan: Fan) -> None:
        section(f"# Fan: {fan.id}")
        get_signal(f"{fan.id}-SP").write(f"webgui.{fan.id}")


__all__ = ["FanWebguiMapper"]
