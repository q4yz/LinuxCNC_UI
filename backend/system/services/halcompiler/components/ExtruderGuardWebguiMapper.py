"""An extruder's cold-extrusion guard -> ``webgui_connections.hal``: the
abort onto halui, the flow % and pressure advance from the machine backend."""
from __future__ import annotations

from models.machineconfig.HardwareJsonModels import Tool

from .ExtruderGuardHalMapper import ExtruderGuardHalMapper


class ExtruderGuardWebguiMapper:
    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def to_lines(tool: Tool, velocity_extrusion: bool = False) -> list[str]:
        tool_id = tool.id
        comp = ExtruderGuardHalMapper.component(tool_id)
        ve = (
            # velocity extrusion only while a program runs (an MDI move after an abort never extrudes)
            [f"net ve-program-running halui.program.is-running => {comp}.program-running"]
            if velocity_extrusion else []
        )
        return ve + [
            f"# Cold-extrusion guard: {tool_id} (machine.hal's extruder-{tool_id})",
            f"net {tool_id}-cold-extrude {comp}.cold-extrude => halui.abort",
            # the flow % (M221, the UI) — scales the moves on a Remora board
            f"net {tool_id}-flow webgui.flow => {comp}.flow-percent",
            # pressure advance (the profile's value, SET_PRESSURE_ADVANCE, M900)
            f"net {tool_id}-pressure-advance webgui.pressure-advance => {comp}.pressure-advance",
            "",
        ]


__all__ = ["ExtruderGuardWebguiMapper"]
