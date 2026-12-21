"""``[analog_input NAME]`` -> `webgui_connections.hal`: exposes the analog
reading onto ``webgui.<id>`` (float) for the I/O card."""
from __future__ import annotations

from models.machineconfig.HardwareJsonModels import AnalogInput


class AnalogInputWebguiMapper:
    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def to_lines(analog_in: AnalogInput) -> list[str]:
        return [
            f"# Analog input: {analog_in.id}",
            f"net {analog_in.id}-in => webgui.{analog_in.id}",
            "",
        ]


__all__ = ["AnalogInputWebguiMapper"]
