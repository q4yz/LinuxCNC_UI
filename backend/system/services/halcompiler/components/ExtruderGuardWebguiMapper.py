"""An extruder's cold-extrusion guard -> ``webgui_connections.hal``: the
abort onto halui, the flow % and pressure advance from the machine backend."""
from __future__ import annotations

from models.machineconfig.HardwareJsonModels import Tool

from .ExtruderGuardHalMapper import ExtruderGuardHalMapper
from ..netlist import get_signal, section


class ExtruderGuardWebguiMapper:
    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def connect(tool: Tool, velocity_extrusion: bool = False) -> None:
        tool_id = tool.id
        comp = ExtruderGuardHalMapper.component(tool_id)
        section(f"# Cold-extrusion guard: {tool_id} (machine.hal's extruder-{tool_id})")
        if velocity_extrusion:
            # velocity extrusion only while a program runs (an MDI move after an abort never extrudes)
            get_signal("ve-program-running").write("halui.program.is-running").read(f"{comp}.program-running")
        get_signal(f"{tool_id}-cold-extrude").write(f"{comp}.cold-extrude").read("halui.abort")
        # the flow % (M221, the UI) — scales the moves on a Remora board
        get_signal(f"{tool_id}-flow").write("webgui.flow").read(f"{comp}.flow-percent")
        # pressure advance (the profile's value, SET_PRESSURE_ADVANCE, M900)
        get_signal(f"{tool_id}-pressure-advance").write("webgui.pressure-advance").read(f"{comp}.pressure-advance")


__all__ = ["ExtruderGuardWebguiMapper"]
