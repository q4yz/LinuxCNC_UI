"""``[z_tilt]`` -> a per-motor offset in each Z joint's position loop
(`.agent/component/z_tilt.md` § 3).

LinuxCNC drives every joint of one axis together; Z tilt needs to move
one Z motor alone. So each Z joint's position command and feedback go
through LinuxCNC's ``offset`` component: the motor gets
``motor-pos-cmd + offset``, motion gets ``motor-pos-fb - offset`` back,
so the planner never sees the correction. The offset ramps to the
target the machine backend writes (``webgui.ztilt-<k>``) through a
``limit2`` at :data:`RAMP_MM_PER_S`, clamped to ``±max_adjust``.

Runs after the stepper mappers: it goes into their two position signals
per Z joint (whichever driver they feed — ``remora.joint.N`` or
``stepgen.N``) rather than every stepper mapper knowing about it.
"""
from __future__ import annotations

from models.machineconfig.HalFragmentModels import SERVO_THREAD, Addf, HalFragment
from models.machineconfig.HardwareJsonModels import ZTilt
from ..netlist import current_netlist, get_signal

#: How fast a correction is applied (mm/s): slow enough for any driver.
RAMP_MM_PER_S = 2.0


class ZTiltHalMapper:
    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def offset_name(index: int) -> str:
        return f"ztilt-{index}"

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def ramp_name(index: int) -> str:
        return f"ztilt-ramp-{index}"

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def target_pin(index: int) -> str:
        """The machine backend's pin (``webgui.<this>``) for motor ``index``."""
        return f"ztilt-{index}"

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def to_fragment(z_tilt: ZTilt) -> HalFragment:
        """Put an offset into every Z joint's position loop."""
        limit = z_tilt.max_adjust
        fragment = HalFragment()
        for k, joint in enumerate(z_tilt.joints):
            offset, ramp = ZTiltHalMapper.offset_name(k), ZTiltHalMapper.ramp_name(k)
            fragment.load("limit2", ramp, order=1, maxv=f"{RAMP_MM_PER_S:g}", min=f"{-limit:g}", max=f"{limit:g}")
            ZTiltHalMapper.insert_offset(fragment, joint, offset, cmd_suffix="-tilt", fb_suffix="-raw", order=1)
            get_signal(f"ztilt-{k}-offset").write(f"{ramp}.out").read(f"{offset}.offset")
        return fragment

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def insert_offset(
        fragment: HalFragment, joint: int, offset: str, *, cmd_suffix: str, fb_suffix: str, order: float
    ) -> None:
        """Put LinuxCNC ``offset`` component ``offset`` between joint
        ``joint`` and its driver (command and feedback). Also used by the
        bed mesh (``BedMeshHalMapper``) with its own signal suffixes."""
        netlist = current_netlist()
        netlist.insert_after(f"joint.{joint}.motor-pos-cmd", cmd_suffix, f"{offset}.in", f"{offset}.out")
        netlist.insert_before(f"joint.{joint}.motor-pos-fb", fb_suffix, f"{offset}.fb-in", f"{offset}.fb-out")
        fragment.load("offset", offset)
        fragment.addf += [
            # Feedback right after the driver read (order 0), output
            # after the motion controller (order 1), before the write.
            Addf(f"{offset}.update-feedback", SERVO_THREAD, order=0),
            Addf(f"{offset}.update-output", SERVO_THREAD, order=order),
        ]


__all__ = ["RAMP_MM_PER_S", "ZTiltHalMapper"]
