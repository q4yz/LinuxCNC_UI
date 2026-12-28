"""``[output_pin NAME]`` -> `webgui_connections.hal`: the UI side
(`.agent/component/io_pins.md`; the realtime half is `OutputPinHalMapper`).
``IoService`` (machine backend) owns the ``webgui.<id>`` pins."""
from __future__ import annotations

from models.machineconfig.HardwareJsonModels import OutputPin
from ..netlist import get_signal, section


class OutputPinWebguiMapper:
    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def connect(output_pin: OutputPin, latched: bool = False) -> None:
        """``latched``: inputs set this output too — the UI is one more
        event into its latch (value + a toggled ``-set``) and reads the
        result back from ``webgui.<id>-state``."""
        pin_id = output_pin.id
        if latched:
            section(f"# Output pin: {pin_id} (latched: the UI and input edges set it)")
            get_signal(f"{pin_id}-ui-value").write(f"webgui.{pin_id}").read(f"{pin_id}-set0.in1")
            get_signal(f"{pin_id}-ui-set").write(f"webgui.{pin_id}-set").read(f"{pin_id}-ui-edge.in")
            get_signal(f"{pin_id}-latched").read(f"webgui.{pin_id}-state")
        elif output_pin.pwm:
            section(f"# Output pin: {pin_id} (PWM)")
            get_signal(f"{pin_id}-value").write(f"webgui.{pin_id}").read(f"{pin_id}-scale.in")
        else:
            section(f"# Output pin: {pin_id}")
            get_signal(f"{pin_id}-out").write(f"webgui.{pin_id}")


__all__ = ["OutputPinWebguiMapper"]
