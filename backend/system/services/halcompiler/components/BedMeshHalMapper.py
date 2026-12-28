"""`[bed_mesh]` -> the realtime `bedmesh` component in `machine.hal`
(`.agent/component/bed_mesh.md`).

`bedmesh` (Remora-m8p `LinuxCNC/Components/BedMesh`, installed by
`scripts/install_hal_components.sh`) interpolates the active mesh every
servo period at the commanded X / Y (`axis.x.pos-cmd`, machine
coordinates) and ramps its `offset` (mm) to that height. The offset goes
into every Z joint's position loop through LinuxCNC's `offset` component,
like Z tilt (`ZTiltHalMapper`): the motor gets `motor-pos-cmd + offset`,
motion gets `motor-pos-fb - offset` back, so the planner never sees it::

    loadrt bedmesh names=bed-mesh
    net bed-mesh-x axis.x.pos-cmd => bed-mesh.x
    net bed-mesh-y axis.y.pos-cmd => bed-mesh.y
    net bed-mesh-offset bed-mesh.offset => zmesh-0.offset zmesh-1.offset

It replaces the userspace `compensation` script, which updated every
50 ms from halui's work-coordinate position and applied the result as
an external offset limited to 20 % of Z's speed: the correction reached Z
10-30 mm after the nozzle had passed (top layers squashed one way and
starved the other, a corner squished, the same in every print).

The machine backend loads `bed_mesh_active.txt` into the component
(`BedMeshLoader`, the `webgui.bed-mesh-*` load pins in
`BedMeshWebguiMapper`). Z's external offset stays for Pause & Inspect and
the live Z offset alone (`PauseInspectWebguiMapper`).
"""

from __future__ import annotations

from models.machineconfig.HalFragmentModels import HalFragment

from .ZTiltHalMapper import ZTiltHalMapper
from ..netlist import get_signal

COMPONENT = "bed-mesh"
#: How fast the offset may change (mm/s): switching on / off, a new mesh.
#: Far above what printing over a mesh needs (slope × speed, ~1 mm/s).
MAX_RATE_MM_PER_S = 5.0


class BedMeshHalMapper:
    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def offset_name(index: int) -> str:
        return f"zmesh-{index}"

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def to_fragment(z_joints: list[int]) -> HalFragment:
        """Put the offset into every Z joint's position loop."""
        fragment = HalFragment()
        # the mesh after the motion controller (order 2), then the offsets
        fragment.load("bedmesh", COMPONENT, order=2, max_rate=f"{MAX_RATE_MM_PER_S:g}")
        get_signal("bed-mesh-x").write("axis.x.pos-cmd").read(f"{COMPONENT}.x")
        get_signal("bed-mesh-y").write("axis.y.pos-cmd").read(f"{COMPONENT}.y")
        if z_joints:
            # no offset while Z homes: it would shift Z's home by the mesh height there
            get_signal("bed-mesh-z-homed").write(f"joint.{z_joints[0]}.homed").read(f"{COMPONENT}.homed")
        for k, joint in enumerate(z_joints):
            offset = BedMeshHalMapper.offset_name(k)
            ZTiltHalMapper.insert_offset(fragment, joint, offset, cmd_suffix="-mesh", fb_suffix="-meshraw", order=2)
            get_signal("bed-mesh-offset").write(f"{COMPONENT}.offset").read(f"{offset}.offset")
        return fragment


__all__ = ["BedMeshHalMapper", "COMPONENT", "MAX_RATE_MM_PER_S"]
