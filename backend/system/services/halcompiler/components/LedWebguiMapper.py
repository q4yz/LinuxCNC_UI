"""``[neopixel NAME]`` -> ``webgui_connections.hal``: the machine backend's
colour per segment (``LedService``) onto its set point signal."""
from __future__ import annotations

from models.machineconfig.HardwareJsonModels import Led

from .LedHalMapper import LedHalMapper
from ..netlist import get_signal, section


class LedWebguiMapper:
    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def connect(led: Led) -> None:
        section(f"# LED: {led.id}")
        for k in range(len(LedHalMapper.segments(led))):
            get_signal(LedHalMapper.segment_signal(led.id, k)).write(f"webgui.{LedHalMapper.segment_pin(led.id, k)}")


__all__ = ["LedWebguiMapper"]
