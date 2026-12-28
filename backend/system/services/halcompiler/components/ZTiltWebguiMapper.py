"""``[z_tilt]`` -> ``webgui_connections.hal``: the machine backend's
per-motor targets (``ZTiltService``) onto the offset ramps."""
from __future__ import annotations

from models.machineconfig.HardwareJsonModels import ZTilt

from .ZTiltHalMapper import ZTiltHalMapper
from ..netlist import get_signal, section


class ZTiltWebguiMapper:
    """The machine backend's target pin per motor onto its ramp."""

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def connect(z_tilt: ZTilt) -> None:
        section("# Z tilt: per-motor offset targets")
        for k in range(len(z_tilt.joints)):
            get_signal(f"ztilt-{k}-target").write(f"webgui.{ZTiltHalMapper.target_pin(k)}").read(f"{ZTiltHalMapper.ramp_name(k)}.in")


__all__ = ["ZTiltWebguiMapper"]
