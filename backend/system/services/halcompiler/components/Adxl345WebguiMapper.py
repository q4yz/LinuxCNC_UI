"""``[adxl345]`` on a CAN node -> ``webgui_connections.hal``: the machine
backend's record pin (``ResonanceService``) onto the sampler."""
from __future__ import annotations

from models.machineconfig.HardwareJsonModels import Adxl345

from .Adxl345HalMapper import SAMPLER, SIGNAL, Adxl345HalMapper
from ..netlist import get_signal, section


class Adxl345WebguiMapper:
    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def connect(adxl: Adxl345 | None) -> None:
        if Adxl345HalMapper.on_node(adxl):
            section("# Accelerometer on the CAN node: recording for the resonance test")
            get_signal(f"{SIGNAL}-record").write("webgui.accel-record").read(f"{SAMPLER}.enable")


__all__ = ["Adxl345WebguiMapper"]
