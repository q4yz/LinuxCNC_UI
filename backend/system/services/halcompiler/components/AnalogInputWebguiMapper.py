"""``[analog_input NAME]`` -> `webgui_connections.hal`: exposes the analog
reading onto ``webgui.<id>`` (float) for the I/O card."""
from __future__ import annotations

from models.machineconfig.HardwareJsonModels import AnalogInput
from ..netlist import get_signal, section


class AnalogInputWebguiMapper:
    # @intent:INT-0300 [analog_input NAME] -> webgui_connections.hal
    @staticmethod
    def connect(analog_in: AnalogInput) -> None:
        section(f"# Analog input: {analog_in.id}")
        get_signal(f"{analog_in.id}-in").read(f"webgui.{analog_in.id}")


__all__ = ["AnalogInputWebguiMapper"]
