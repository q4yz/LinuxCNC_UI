"""Input shaping, skew correction and the resonance test signal on the X / Y
joints -> the Remora ``jointshape`` component (Remora-m8p
``LinuxCNC/Components/JointShape``, installed by
``scripts/install_hal_components.sh``).

Emitted on a Cartesian Remora machine with ``[input_shaper]``,
``[skew_correction]`` or ``[adxl345]``: one instance per X / Y joint, between
the joint and its step generator (`RemoraStepperHalMapper` leaves those nets
out)::

    loadrt jointshape names=shape-j0,shape-j1
    addf shape-j0 servo-thread
    setp shape-j0.shaper-type [INPUT_SHAPER]TYPE_X   # zv 1, mzv 2, zvd 3, ei 4
    setp shape-j0.damping 0.1
    net j0pos-cmd joint.0.motor-pos-cmd => shape-j0.pos-cmd-in
    net j0pos-cmd-shaped shape-j0.pos-cmd-out => remora.joint.0.pos-cmd
    net j0pos-fb remora.joint.0.pos-fb => shape-j0.pos-fb-in
    net j0pos-fb-shaped shape-j0.pos-fb-out => joint.0.motor-pos-fb
    net j1pos-cmd => shape-j0.skew-ref     # X gets x - factor * y
    net shaper-enable motion.motion-enabled => shape-j0.enable shape-j1.enable

The live values come from the UI (``webgui_connections.hal``): the shaper
frequencies (``webgui.shaper-freq-x`` / ``-y``), the skew factor
(``webgui.skew-xy``) and the resonance test (``webgui.resonance-amp-x`` /
``-y``, ``webgui.resonance-freq``) — ``ShaperService`` starts them at the
profile's values.

On CoreXY the shapers act on the Cartesian X / Y *before* the CoreXY mixing
(`CoreXyHalMapper` with ``shaped``): ``pos-cmd-out`` feeds the mixing
instead of a step generator, ``pos-fb-in`` takes the recovered X / Y::

    net j0pos-cmd-shaped shape-j0.pos-cmd-out     (=> corexy-a / -b inputs)
    net j0pos-fb => shape-j0.pos-fb-in             (<= corexy-x.out)
"""
from __future__ import annotations

from typing import Any

from models.machineconfig.HardwareJsonModels import InputShaper
from models.machineconfig.HalFragmentModels import SERVO_THREAD, Addf, HalFragment
from models.machineconfig.PinModels import CapabilityClass

from models.machineconfig.HardwareRecords import HardwareRecords

SHAPER_TYPES = {"zv": 1, "mzv": 2, "zvd": 3, "ei": 4}
INI_SECTION = "INPUT_SHAPER"


#: webgui pin: the delay every joint runs behind the planner (s), the
#: largest shaper's mean delay (``ShaperService``).
ALIGN_DELAY_PIN = "shaper-align-delay"


class JointShapeHalMapper:
    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def component(joint: int) -> str:
        """The joint's ``jointshape`` instance."""
        return f"shape-j{joint}"

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def align_component(joint: int) -> str:
        """The ``jointshape`` instance (shaper off: a pure delay) on a joint
        without a shaper."""
        return f"align-j{joint}"

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def aligned_joints(payload: dict[str, Any]) -> list[int]:
        """Every joint without a shaper (Z, the extruder, ...) on a machine
        with shapers: they get the shapers' delay, so all joints stay in step."""
        shaped = JointShapeHalMapper.shaped_joints(payload)
        if not shaped:
            return []
        return sorted(j.joint_number for j in HardwareRecords.joints(payload) if j.joint_number not in shaped)

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def align_fragment(joints: list[int], fragments: list[HalFragment]) -> HalFragment:
        """Time alignment (`.agent/component/input_shaper.md`): a shaper
        delays X / Y by its mean delay (EI at 74 Hz ~5.7 ms) while Z and the
        extruder ran undelayed — at 300 mm/s the Z hop came down and the
        extruder pushed 1.7 mm early (scraping, blobs where walls start).
        Every other joint gets a ``jointshape`` with the shaper off, a pure
        delay of ``align-delay``, closest to motion (spliced last, run right
        after the motion controller: before Z tilt, the bed mesh and the
        extruder component). Splices ``fragments`` in place."""
        fragment = HalFragment()
        if not joints:
            return fragment
        comps = [JointShapeHalMapper.align_component(n) for n in joints]
        fragment.loadrt.append(f"loadrt jointshape names={','.join(comps)}")
        for n, comp in zip(joints, comps):
            from .ZTiltHalMapper import ZTiltHalMapper

            ZTiltHalMapper._splice(
                fragments, n, comp, cmd_suffix="-align", fb_suffix="-alignraw", what="shaper alignment",
                pins=("pos-cmd-in", "pos-cmd-out", "pos-fb-in", "pos-fb-out"),
            )
            fragment.addf.append(Addf(comp, SERVO_THREAD, order=1))
            fragment.setp.append(f"setp {comp}.shaper-type 0")
        fragment.nets.append(f"net shaper-enable => {' '.join(f'{c}.enable' for c in comps)}")
        return fragment

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def shaped_joints(payload: dict[str, Any]) -> dict[int, str]:
        """Joint number -> ``"x"`` / ``"y"`` for the joints that get a
        ``jointshape`` (empty when the machine wants none or cannot have it)."""
        wanted = any(
            record is not None
            for record in (
                HardwareRecords.input_shaper(payload),
                HardwareRecords.skew_correction(payload),
                HardwareRecords.adxl345(payload),
            )
        )
        if not wanted:
            return {}
        from ..HalAssembler import HalAssembler

        if HalAssembler(payload)._capability_class() is not CapabilityClass.POSITION:
            return {}
        joints: dict[int, str] = {}
        for axis in HardwareRecords.axes(payload):
            letter = axis.id.lower()
            if letter in ("x", "y"):
                for number in axis.joint_numbers:
                    joints[number] = letter
        return joints

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def ini_shaper_types(payload: dict[str, Any]) -> dict[str, int] | None:
        """machine.ini ``[INPUT_SHAPER] TYPE_X / TYPE_Y`` (jointshape codes) for a
        machine with the component, else ``None``."""
        if not JointShapeHalMapper.shaped_joints(payload):
            return None
        shaper = HardwareRecords.input_shaper(payload) or InputShaper()
        return {"x": SHAPER_TYPES[shaper.type_x], "y": SHAPER_TYPES[shaper.type_y]}

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def to_fragment(shaper: InputShaper | None, joints: dict[int, str], corexy: bool = False) -> HalFragment:
        """``corexy``: the shapers feed the CoreXY mixing (see the module docstring)."""
        fragment = HalFragment()
        if not joints:
            return fragment
        shaper = shaper or InputShaper()
        names = ",".join(JointShapeHalMapper.component(n) for n in sorted(joints))
        fragment.loadrt.append(f"loadrt jointshape names={names}")
        y_joints = sorted(n for n, letter in joints.items() if letter == "y")
        for n in sorted(joints):
            letter = joints[n]
            comp = JointShapeHalMapper.component(n)
            fragment.addf.append(Addf(comp, SERVO_THREAD, order=2))
            # machine.ini [INPUT_SHAPER] (calibration.ini overrides it at start)
            fragment.setp.append(f"setp {comp}.shaper-type [{INI_SECTION}]TYPE_{letter.upper()}")
            damping = shaper.damping_x if letter == "x" else shaper.damping_y
            fragment.setp.append(f"setp {comp}.damping {damping:g}")
            if corexy:
                stepgen = [f"net j{n}pos-cmd-shaped {comp}.pos-cmd-out", f"net j{n}pos-fb => {comp}.pos-fb-in"]
            else:
                stepgen = [
                    f"net j{n}pos-cmd-shaped {comp}.pos-cmd-out => remora.joint.{n}.pos-cmd",
                    f"net j{n}pos-fb remora.joint.{n}.pos-fb => {comp}.pos-fb-in",
                ]
            fragment.nets.extend([
                f"net j{n}pos-cmd joint.{n}.motor-pos-cmd => {comp}.pos-cmd-in",
                stepgen[0],
                stepgen[1],
                f"net j{n}pos-fb-shaped {comp}.pos-fb-out => joint.{n}.motor-pos-fb",
            ])
            if letter == "x" and y_joints:
                fragment.nets.append(f"net j{y_joints[0]}pos-cmd => {comp}.skew-ref")
        # Off / E-stop: LinuxCNC copies the feedback into the command; the
        # shaper is bypassed then (its delays made that loop ring).
        enables = " ".join(f"{JointShapeHalMapper.component(n)}.enable" for n in sorted(joints))
        fragment.nets.append(f"net shaper-enable motion.motion-enabled => {enables}")
        return fragment


__all__ = ["ALIGN_DELAY_PIN", "INI_SECTION", "SHAPER_TYPES", "JointShapeHalMapper"]
