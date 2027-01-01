"""`[probe]` + `[tool_length_sensor]` -> :class:`HalFragment` (`.agent/component/probe.md`)."""

from __future__ import annotations

from mappers.machineconfig import PinStringMapper
from models.machineconfig.HardwareJsonModels import Probe, ToolLengthSensor
from models.machineconfig.HalFragmentModels import HalFragment, PinRequest, PinRole
from ..netlist import Signal, get_signal
from ..signals import PROBE_INPUT

PROBE_SIGNAL = "probe-in"
TOOL_LENGTH_SENSOR_SIGNAL = "tool-length-sensor-in"
MOTION_PROBE_INPUT = "motion.probe-input"
MOTION_TYPE_FLOAT = "probe-mtype"
PROBING_WINDOW = "probe-probing"
PROBE_GATE = "probe-gate"
#: ``motion.motion-type`` during G38.x (EMC_MOTION_TYPE_PROBING).
MOTION_TYPE_PROBING = 5


class ProbeHalMapper:
    """Wires the probe and the tool-length sensor into `motion.probe-input`."""

    # @intent:INT-0325 [probe] + [tool_length_sensor] -> :class:HalFragment
    @staticmethod
    def to_fragment(
        probe: Probe | None,
        tool_length_sensor: ToolLengthSensor | None = None,
        z_home_joints: list[int] | None = None,
        latch_joint: int | None = None,
    ) -> HalFragment:
        """``z_home_joints`` (``probe:z_virtual_endstop``): the touch probe
        is also the home switch of these joints — wired ungated::

            net probe-in => joint.2.home-sw-in joint.3.home-sw-in ...
        """
        fragment = HalFragment()
        probe_pin = probe.pin if probe is not None else None
        sensor_pin = tool_length_sensor.pin if tool_length_sensor is not None else None
        if probe_pin:
            fragment.requests.append(
                PinRequest(signal=PROBE_SIGNAL, role=PinRole.DIGITAL_IN,
                           pin=PinStringMapper.from_string(probe_pin), owner="probe", latch_joint=latch_joint)
            )
            get_signal(PROBE_SIGNAL).read(*(f"joint.{j}.home-sw-in" for j in z_home_joints or []))
            PROBE_INPUT.write(ProbeHalMapper._gate_to_probing_moves(fragment))
        if sensor_pin:
            fragment.requests.append(
                PinRequest(signal=TOOL_LENGTH_SENSOR_SIGNAL, role=PinRole.DIGITAL_IN,
                           pin=PinStringMapper.from_string(sensor_pin), owner="tool_length_sensor")
            )
            PROBE_INPUT.write(get_signal(TOOL_LENGTH_SENSOR_SIGNAL))
        # Both switches: either one trips the probe input. The OR
        # runs after both and before motion reads it (order 0.5, signals.py).
        PROBE_INPUT.read(MOTION_PROBE_INPUT)
        return fragment

    # @intent:INT-0325 [probe] + [tool_length_sensor] -> :class:HalFragment
    @staticmethod
    def _gate_to_probing_moves(fragment: HalFragment) -> Signal:
        """Passes ``probe-in`` only while ``motion.motion-type`` is
        :data:`MOTION_TYPE_PROBING` (see INT-0325); returns the
        gated signal."""
        # In data-flow order, with the input stage (order 0).
        fragment.load("conv_s32_float", MOTION_TYPE_FLOAT, order=0)
        fragment.load("wcomp", PROBING_WINDOW, order=0, min=MOTION_TYPE_PROBING - 0.5, max=MOTION_TYPE_PROBING + 0.5)
        fragment.load("and2", PROBE_GATE, order=0)
        get_signal("probe-motion-type").write("motion.motion-type").read(f"{MOTION_TYPE_FLOAT}.in")
        get_signal("probe-motion-type-f").write(f"{MOTION_TYPE_FLOAT}.out").read(f"{PROBING_WINDOW}.in")
        get_signal("probe-allowed").write(f"{PROBING_WINDOW}.out").read(f"{PROBE_GATE}.in1")
        get_signal(PROBE_SIGNAL).read(f"{PROBE_GATE}.in0")
        return get_signal("probe-gated").write(f"{PROBE_GATE}.out")


__all__ = ["ProbeHalMapper"]
