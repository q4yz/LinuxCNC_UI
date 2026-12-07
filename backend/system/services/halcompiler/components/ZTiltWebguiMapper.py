"""``[z_tilt]`` -> ``webgui_connections.hal``: the machine backend's
per-motor targets (``ZTiltService``) onto the offset ramps."""
from __future__ import annotations

from models.machineconfig.HardwareJsonModels import ZTilt

from .ZTiltHalMapper import ZTiltHalMapper


class ZTiltWebguiMapper:
    """The machine backend's target pin per motor onto its ramp."""

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def to_lines(z_tilt: ZTilt) -> list[str]:
        lines = ["# Z tilt: per-motor offset targets"]
        for k in range(len(z_tilt.joints)):
            lines.append(f"net ztilt-{k}-target webgui.{ZTiltHalMapper.target_pin(k)} => {ZTiltHalMapper.ramp_name(k)}.in")
        return lines + [""]


__all__ = ["ZTiltWebguiMapper"]
