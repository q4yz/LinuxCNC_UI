"""An extruder's cold-extrusion guard (Klipper's ``min_extrude_temp``,
`.agent/component/exturder.md` § 3) -> the Remora `extruder` component.

`extruder` (Remora-m8p `LinuxCNC/Components/Extruder/extruder.comp`,
installed by `scripts/install_hal_components.sh`) raises `cold-extrude`
while the extruder joint is commanded to move (`joint.N.vel-cmd`, extrude
or retract) and the hotend reads below `min-extrude-temp`:

    machine.hal:
    loadrt extruder names=extruder-<id>
    addf extruder-<id> servo-thread
    setp extruder-<id>.min-extrude-temp <min_extrude_temp || 170>
    net <sensor>-PV => extruder-<id>.current-temp
    net <id>-vel-cmd joint.<n>.vel-cmd => extruder-<id>.vel-cmd
    net <id>-homing joint.<n>.homing => extruder-<id>.homing

    webgui_connections.hal (halui pins exist only there):
    net <id>-cold-extrude extruder-<id>.cold-extrude => halui.abort

Homing sets the extruder's position in place, a one-period `vel-cmd`
spike: the component ignores the joint while it homes and only stops a
move that lasted `min-extrude-time` (50 ms).

**Flow** (``M221``, the UI's flow %): on a Remora board the extruder
joint's position command and feedback go through the component, which
scales the extruder's moves by ``flow-percent`` (``webgui.flow``) —
rebased on every change, so a new factor never jumps the position:

    net j<n>pos-cmd joint.<n>.motor-pos-cmd => extruder-<id>.pos-cmd-in
    net j<n>pos-cmd-flow extruder-<id>.pos-cmd-out => remora.joint.<n>.pos-cmd
    net j<n>pos-fb remora.joint.<n>.pos-fb => extruder-<id>.pos-fb-in
    net j<n>pos-fb-flow extruder-<id>.pos-fb-out => joint.<n>.motor-pos-fb

`halui.abort` stops the program / MDI move, as Klipper refuses an
"extrude below minimum temp"; the component prints the error. The motor
enable is not gated: a disabled stepper would let LinuxCNC's commanded
position run away from the real one. An extruder without a sensor or
without a motion joint gets no guard.
"""
from __future__ import annotations

from typing import Iterable, Optional

from models.machineconfig.HardwareJsonModels import Stepper, Tool
from models.machineconfig.HalFragmentModels import HalFragment
from ..netlist import get_signal

#: Klipper's default ``min_extrude_temp`` (°C).
DEFAULT_MIN_EXTRUDE_TEMP = 170.0


class ExtruderGuardHalMapper:
    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def component(tool_id: str) -> str:
        """The tool's ``extruder`` component instance."""
        return f"extruder-{tool_id}"

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def guarded_joint(tool: Tool, joints: Iterable[Stepper]) -> Optional[int]:
        """The extruder ``tool``'s joint number when it gets a guard (a sensor
        and a motion joint), else ``None``."""
        if tool.type != "extruder" or not tool.sensor:
            return None
        return next((j.joint_number for j in joints if j.id == tool.id), None)

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def to_fragment(
        tool: Tool, joint_number: int, flow: bool = False, xy_joints: tuple[int, int] | None = None,
        velocity_extrusion: bool = False,
    ) -> HalFragment:
        """``flow``: route the joint's position through the component
        (Remora: `RemoraStepperHalMapper` leaves those nets out).
        ``xy_joints``: the X / Y joints, whose ``vel-cmd`` tell pressure
        advance when the head moves (none: PA never applies)."""
        tool_id = tool.id
        comp = ExtruderGuardHalMapper.component(tool_id)
        min_temp = DEFAULT_MIN_EXTRUDE_TEMP if tool.min_extrude_temp is None else tool.min_extrude_temp
        fragment = HalFragment()
        # after motion (order 1): reads this period's vel-cmd
        fragment.load("extruder", comp, order=2, min_extrude_temp=f"{min_temp:g}")
        if tool.pressure_advance_smooth_time is not None:
            fragment.set(comp, pa_smooth_time=f"{tool.pressure_advance_smooth_time:g}")
        get_signal(f"{tool.sensor}-PV").read(f"{comp}.current-temp")
        get_signal(f"{tool_id}-vel-cmd").write(f"joint.{joint_number}.vel-cmd").read(f"{comp}.vel-cmd")
        # homing sets the position in place: no guard meanwhile
        get_signal(f"{tool_id}-homing").write(f"joint.{joint_number}.homing").read(f"{comp}.homing")
        # the machine is on: velocity extrusion's gate (it stayed FALSE
        # unconnected, so printing moves extruded nothing)
        get_signal("machine-enabled").write("motion.motion-enabled").read(f"{comp}.machine-enabled")
        # Pressure advance only while X / Y move, and never pushing the
        # stepgen past the joint's MAX_VELOCITY (a CAN node's step-rate limit).
        if xy_joints is not None:
            for axis, joint in zip("xy", xy_joints):
                get_signal(f"{tool_id}-vel-{axis}").write(f"joint.{joint}.vel-cmd").read(f"{comp}.vel-{axis}")
        fragment.set(comp, max_velocity=f"[JOINT_{joint_number}]MAX_VELOCITY")
        if flow:
            n = joint_number
            get_signal(f"j{n}pos-cmd").write(f"joint.{n}.motor-pos-cmd").read(f"{comp}.pos-cmd-in")
            get_signal(f"j{n}pos-cmd-flow").write(f"{comp}.pos-cmd-out").read(f"remora.joint.{n}.pos-cmd")
            get_signal(f"j{n}pos-fb").write(f"remora.joint.{n}.pos-fb").read(f"{comp}.pos-fb-in")
            get_signal(f"j{n}pos-fb-flow").write(f"{comp}.pos-fb-out").read(f"joint.{n}.motor-pos-fb")
        if flow and velocity_extrusion:
            # Velocity extrusion (core.velocity_extrusion): the ratio (M67),
            # the path speed and the move type (feed / arc only extrude).
            from core.velocity_extrusion import VE_AOUT

            get_signal("ve-ratio").write(f"motion.analog-out-{VE_AOUT:02d}").read(f"{comp}.ve-ratio")
            # the tool's real speed, measured from the commanded position:
            # motion.current-vel is the SUM of both segments' speeds in a
            # corner blend (over-extruded corners, seams, top layers)
            for axis in "xyz":
                get_signal(f"ve-pos-{axis}").write(f"axis.{axis}.pos-cmd").read(f"{comp}.pos-{axis}")
            get_signal("ve-motion-type").write("motion.motion-type").read(f"{comp}.motion-type")
        return fragment


__all__ = ["DEFAULT_MIN_EXTRUDE_TEMP", "ExtruderGuardHalMapper"]
