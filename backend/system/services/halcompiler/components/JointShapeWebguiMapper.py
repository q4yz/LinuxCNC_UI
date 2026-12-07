"""Input shaper / skew / resonance test -> ``webgui_connections.hal``:
the machine backend's ``ShaperService`` pins onto each ``shape-j<n>``."""
from __future__ import annotations

from .JointShapeHalMapper import ALIGN_DELAY_PIN, JointShapeHalMapper


class JointShapeWebguiMapper:
    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def to_lines(joints: dict[int, str], aligned: list[int] | None = None, ve_component: str | None = None) -> list[str]:
        """``aligned``: the joints with an ``align-j<n>`` (no shaper);
        ``ve_component``: the extruder component doing velocity extrusion
        (its ``ve-delay`` takes the same delay)."""
        if not joints:
            return []
        lines = ["# Input shaper / skew / resonance test (machine.hal's shape-j<n>)"]
        for letter in ("x", "y"):
            comps = [JointShapeHalMapper.component(n) for n, l in sorted(joints.items()) if l == letter]
            if not comps:
                continue
            lines.append(f"net shaper-freq-{letter} webgui.shaper-freq-{letter} => " + " ".join(f"{c}.shaper-freq" for c in comps))
            lines.append(f"net resonance-amp-{letter} webgui.resonance-amp-{letter} => " + " ".join(f"{c}.test-amp" for c in comps))
            if letter == "x":
                lines.append("net skew-xy webgui.skew-xy => " + " ".join(f"{c}.skew-factor" for c in comps))
        lines.append("net resonance-freq webgui.resonance-freq => " + " ".join(f"{JointShapeHalMapper.component(n)}.test-freq" for n in sorted(joints)))
        # time alignment: every jointshape runs this far behind the planner
        comps = [JointShapeHalMapper.component(n) for n in sorted(joints)]
        comps += [JointShapeHalMapper.align_component(n) for n in (aligned or [])]
        readers = [f"{c}.align-delay" for c in comps] + ([f"{ve_component}.ve-delay"] if ve_component else [])
        lines.append(f"net {ALIGN_DELAY_PIN} webgui.{ALIGN_DELAY_PIN} => " + " ".join(readers))
        lines.append("")
        return lines


__all__ = ["JointShapeWebguiMapper"]
