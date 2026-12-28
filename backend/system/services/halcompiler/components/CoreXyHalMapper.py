"""``[machine] kinematics: corexy`` -> the CoreXY math in HAL, between
LinuxCNC's joints and the Remora step generators
(`.agent/component/corexy.md`).

LinuxCNC keeps ``trivkins`` with Cartesian joints X and Y — homing,
endstops and soft limits stay per axis — and HAL turns them into the two
belt motors, Klipper's convention (``[stepper_x]`` = motor A,
``[stepper_y]`` = motor B):

    command   A = X + Y      B = X - Y
    feedback  X = (A + B)/2  Y = (A - B)/2

Stock ``sum2`` components, no ``corexykins``. Motor A is the Remora joint
of the X joint number, motor B that of Y; their ``pos-cmd`` / ``pos-fb``
nets replace `RemoraStepperHalMapper`'s direct ones.

With input shaping / skew (``shaped``: `JointShapeHalMapper` on the X / Y
joints) the shapers sit *before* the mixing — they shape the Cartesian X
and Y, as Klipper does on CoreXY — and get the recovered X / Y back::

    joint.X.motor-pos-cmd -> shape-jX -> j<X>pos-cmd-shaped -> A, B -> motors
    motors -> X, Y feedback -> j<X>pos-fb -> shape-jX -> joint.X.motor-pos-fb

The mixing is linear, so a stepgen error on A / B maps back to the X / Y
error the shaper expects.
"""

from __future__ import annotations

from models.machineconfig.HalFragmentModels import HalFragment
from ..netlist import get_signal

A_CMD, B_CMD, X_FB, Y_FB = "corexy-a", "corexy-b", "corexy-x", "corexy-y"


class CoreXyHalMapper:
    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def to_fragment(x: int, y: int, shaped: bool = False) -> HalFragment:
        """``x`` / ``y``: the joint numbers of the X and Y axes. ``shaped``:
        their ``jointshape`` instances feed the mixing and take its feedback."""
        fragment = HalFragment()
        # feedback right after remora.read (0), so motion / the shapers
        # see this period's position; the motor commands after motion
        # and the shapers (2), before remora.write (3)
        fragment.load("sum2", X_FB, order=0, gain0=0.5, gain1=0.5)
        fragment.load("sum2", Y_FB, order=0, gain0=0.5, gain1=-0.5)
        fragment.load("sum2", A_CMD, order=2)
        fragment.load("sum2", B_CMD, order=2, gain1=-1)

        for k, (joint, feedback) in enumerate(((x, X_FB), (y, Y_FB))):
            if shaped:
                command = get_signal(f"j{joint}pos-cmd-shaped")
                get_signal(f"j{joint}pos-fb").write(f"{feedback}.out")
            else:
                command = get_signal(f"j{joint}pos-cmd").write(f"joint.{joint}.motor-pos-cmd")
                get_signal(f"j{joint}pos-fb").write(f"{feedback}.out").read(f"joint.{joint}.motor-pos-fb")
            command.read(f"{A_CMD}.in{k}", f"{B_CMD}.in{k}")
        for k, (motor, joint, mixed) in enumerate((("a", x, A_CMD), ("b", y, B_CMD))):
            get_signal(f"corexy-{motor}-cmd").write(f"{mixed}.out").read(f"remora.joint.{joint}.pos-cmd")
            get_signal(f"corexy-{motor}-fb").write(f"remora.joint.{joint}.pos-fb").read(f"{X_FB}.in{k}", f"{Y_FB}.in{k}")
        return fragment


__all__ = ["CoreXyHalMapper"]


__all__ = ["CoreXyHalMapper"]
