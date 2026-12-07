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

from models.machineconfig.HalFragmentModels import SERVO_THREAD, Addf, HalFragment

from .ZTiltHalMapper import ZTiltHalMapper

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
    def to_fragment(z_joints: list[int], fragments: list[HalFragment]) -> HalFragment:
        """Splice the offset into every Z joint of ``fragments`` (in place);
        the new components as their own fragment."""
        offsets = [BedMeshHalMapper.offset_name(k) for k in range(len(z_joints))]
        fragment = HalFragment(
            loadrt=[f"loadrt bedmesh names={COMPONENT}"]
            + ([f"loadrt offset names={','.join(offsets)}"] if offsets else []),
            # the mesh after the motion controller (order 2), then the offsets
            addf=[Addf(COMPONENT, SERVO_THREAD, order=2)],
            setp=[f"setp {COMPONENT}.max-rate {MAX_RATE_MM_PER_S:g}"],
            nets=[
                f"net bed-mesh-x axis.x.pos-cmd => {COMPONENT}.x",
                f"net bed-mesh-y axis.y.pos-cmd => {COMPONENT}.y",
            ],
        )
        if z_joints:
            # no offset while Z homes: it would shift Z's home by the mesh height there
            fragment.nets.append(f"net bed-mesh-z-homed joint.{z_joints[0]}.homed => {COMPONENT}.homed")
        for joint, offset in zip(z_joints, offsets):
            ZTiltHalMapper._splice(fragments, joint, offset, cmd_suffix="-mesh", fb_suffix="-meshraw", what="bed_mesh")
            fragment.addf += [
                Addf(f"{offset}.update-feedback", SERVO_THREAD, order=0),
                Addf(f"{offset}.update-output", SERVO_THREAD, order=2),
            ]
        if offsets:
            fragment.nets.append(
                f"net bed-mesh-offset {COMPONENT}.offset => {' '.join(f'{o}.offset' for o in offsets)}"
            )
        return fragment


__all__ = ["BedMeshHalMapper", "COMPONENT", "MAX_RATE_MM_PER_S"]
