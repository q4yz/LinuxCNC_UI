"""`[bed_mesh]` -> `webgui_connections.hal`: the machine backend's pins for
the realtime `bedmesh` component (`.agent/component/bed_mesh.md`; the
realtime half is `BedMeshHalMapper`).

`webgui.bed-mesh-enable` is the UI's on/off switch (`BedMeshService`);
the `webgui.bed-mesh-load-*` / grid pins load the active mesh into the
component (`BedMeshLoader`: one point per strobe, then a commit).
"""

from __future__ import annotations

from .BedMeshHalMapper import COMPONENT
from ..netlist import get_signal, section

#: webgui pin (machine backend) -> bedmesh pin
LOAD_PINS = (
    ("bed-mesh-enable", "enable"),
    ("bed-mesh-load-index", "load-index"),
    ("bed-mesh-load-value", "load-value"),
    ("bed-mesh-load-strobe", "load-strobe"),
    ("bed-mesh-nx", "nx"),
    ("bed-mesh-ny", "ny"),
    ("bed-mesh-x-min", "x-min"),
    ("bed-mesh-x-max", "x-max"),
    ("bed-mesh-y-min", "y-min"),
    ("bed-mesh-y-max", "y-max"),
    ("bed-mesh-commit", "commit"),
)


class BedMeshWebguiMapper:
    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def connect() -> None:
        section("# Bed mesh Z compensation (realtime bedmesh component)")
        for pin, target in LOAD_PINS:
            get_signal(pin).write(f"webgui.{pin}").read(f"{COMPONENT}.{target}")


__all__ = ["BedMeshWebguiMapper", "LOAD_PINS"]
