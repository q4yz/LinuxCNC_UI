"""``[input_pin NAME]`` -> `webgui_connections.hal`: the reading onto
``webgui.<id>`` and the halui MDI edges (the realtime half is
`InputPinHalMapper`)."""
from __future__ import annotations

from models.machineconfig.HardwareJsonModels import InputPin
from models.machineconfig.InputPinActionModels import MdiCommand
from ..netlist import get_signal, section


class InputPinWebguiMapper:
    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def connect(input_pin: InputPin, commands: list[MdiCommand]) -> None:
        pin_id = input_pin.id
        section(f"# Input pin: {pin_id}")
        pressed = get_signal(f"{pin_id}-in").read(f"webgui.{pin_id}")
        for command in commands:
            if command.input_id == pin_id:
                edge = pressed if command.edge == "rising" else get_signal(f"{pin_id}-released").write(f"{pin_id}-released.out")
                edge.read(f"halui.mdi-command-{command.index:02d}")


__all__ = ["InputPinWebguiMapper"]
