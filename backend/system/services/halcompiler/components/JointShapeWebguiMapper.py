"""Input shaper / skew / resonance test -> ``webgui_connections.hal``:
the machine backend's ``ShaperService`` pins onto each ``shape-j<n>``."""
from __future__ import annotations

from .JointShapeHalMapper import ALIGN_DELAY_PIN, JointShapeHalMapper
from ..netlist import get_signal, section


class JointShapeWebguiMapper:
    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def connect(joints: dict[int, str], aligned: list[int] | None = None, ve_component: str | None = None) -> None:
        """``aligned``: the joints with an ``align-j<n>`` (no shaper);
        ``ve_component``: the extruder component doing velocity extrusion
        (its ``ve-delay`` takes the same delay)."""
        if not joints:
            return
        section("# Input shaper / skew / resonance test (machine.hal's shape-j<n>)")
        resonance = get_signal("resonance-freq").write("webgui.resonance-freq")
        delay = get_signal(ALIGN_DELAY_PIN).write(f"webgui.{ALIGN_DELAY_PIN}")
        for n, letter in sorted(joints.items()):
            comp = JointShapeHalMapper.component(n)
            get_signal(f"shaper-freq-{letter}").write(f"webgui.shaper-freq-{letter}").read(f"{comp}.shaper-freq")
            get_signal(f"resonance-amp-{letter}").write(f"webgui.resonance-amp-{letter}").read(f"{comp}.test-amp")
            if letter == "x":
                get_signal("skew-xy").write("webgui.skew-xy").read(f"{comp}.skew-factor")
            resonance.read(f"{comp}.test-freq")
            # time alignment: every jointshape runs this far behind the planner
            delay.read(f"{comp}.align-delay")
        delay.read(*(f"{JointShapeHalMapper.align_component(n)}.align-delay" for n in aligned or []))
        if ve_component:
            delay.read(f"{ve_component}.ve-delay")


__all__ = ["JointShapeWebguiMapper"]
