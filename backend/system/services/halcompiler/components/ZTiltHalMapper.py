"""``[z_tilt]`` -> a per-motor offset in each Z joint's position loop
(`.agent/component/z_tilt.md` § 3).

LinuxCNC drives every joint of one axis together; Z tilt needs to move
one Z motor alone. So each Z joint's position command and feedback go
through LinuxCNC's ``offset`` component: the motor gets
``motor-pos-cmd + offset``, motion gets ``motor-pos-fb - offset`` back,
so the planner never sees the correction. The offset ramps to the
target the machine backend writes (``webgui.ztilt-<k>``) through a
``limit2`` at :data:`RAMP_MM_PER_S`, clamped to ``±max_adjust``.

Runs after the stepper mappers: it rewrites their two position nets per
Z joint (whichever driver they feed — ``remora.joint.N`` or
``stepgen.N``) rather than every stepper mapper knowing about it.
"""
from __future__ import annotations

from models.machineconfig.HalFragmentModels import SERVO_THREAD, Addf, HalFragment
from models.machineconfig.HardwareJsonModels import ZTilt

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
    def to_fragment(z_tilt: ZTilt, fragments: list[HalFragment]) -> HalFragment:
        """Splice the offsets into ``fragments`` (in place); the new
        components as their own fragment."""
        joints = z_tilt.joints
        limit = z_tilt.max_adjust
        offsets = [ZTiltHalMapper.offset_name(k) for k in range(len(joints))]
        ramps = [ZTiltHalMapper.ramp_name(k) for k in range(len(joints))]
        fragment = HalFragment(
            loadrt=[f"loadrt offset names={','.join(offsets)}", f"loadrt limit2 names={','.join(ramps)}"],
        )
        for k, joint in enumerate(joints):
            offset, ramp = offsets[k], ramps[k]
            ZTiltHalMapper._splice(fragments, joint, offset)
            fragment.addf += [
                # Feedback right after the driver read (order 0), output
                # after the motion controller (order 1), before the write.
                Addf(f"{offset}.update-feedback", SERVO_THREAD, order=0),
                Addf(ramp, SERVO_THREAD, order=1),
                Addf(f"{offset}.update-output", SERVO_THREAD, order=1),
            ]
            fragment.setp += [
                f"setp {ramp}.maxv {RAMP_MM_PER_S:g}",
                f"setp {ramp}.min {-limit:g}",
                f"setp {ramp}.max {limit:g}",
            ]
            fragment.nets.append(f"net ztilt-{k}-offset {ramp}.out => {offset}.offset")
        return fragment

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def _splice(
        fragments: list[HalFragment], joint: int, offset: str,
        cmd_suffix: str = "-tilt", fb_suffix: str = "-raw", what: str = "z_tilt",
        pins: tuple[str, str, str, str] = ("in", "out", "fb-in", "fb-out"),
    ) -> None:
        """Put LinuxCNC ``offset`` component ``offset`` between joint
        ``joint`` and its driver (command and feedback). Also used by the
        bed mesh (``BedMeshHalMapper``) with its own signal suffixes."""
        cmd_pin, fb_pin = f"joint.{joint}.motor-pos-cmd", f"joint.{joint}.motor-pos-fb"
        p_in, p_out, p_fb_in, p_fb_out = pins
        found = {"cmd": False, "fb": False}
        for fragment in fragments:
            rewritten: list[str] = []
            for line in fragment.nets:
                words = line.split()
                # net <sig> joint.N.motor-pos-cmd => <driver input...>
                if len(words) >= 5 and words[0] == "net" and words[2] == cmd_pin and words[3] == "=>":
                    signal = words[1]
                    rewritten.append(f"net {signal} {cmd_pin} => {offset}.{p_in}")
                    rewritten.append(f"net {signal}{cmd_suffix} {offset}.{p_out} => {' '.join(words[4:])}")
                    found["cmd"] = True
                # net <sig> <driver output> => joint.N.motor-pos-fb
                elif len(words) == 5 and words[0] == "net" and words[3] == "=>" and words[4] == fb_pin:
                    signal = words[1]
                    rewritten.append(f"net {signal}{fb_suffix} {words[2]} => {offset}.{p_fb_in}")
                    rewritten.append(f"net {signal} {offset}.{p_fb_out} => {fb_pin}")
                    found["fb"] = True
                else:
                    rewritten.append(line)
            fragment.nets = rewritten
        if not all(found.values()):
            raise ValueError(f"{what}: no position command / feedback nets for joint {joint} to put the offset in")


__all__ = ["RAMP_MM_PER_S", "ZTiltHalMapper"]
