"""One heater/extruder tool's setpoint/reading/fan -> `webgui_connections.hal`."""

from __future__ import annotations

from models.machineconfig.HardwareJsonModels import Tool

from .HeaterHalMapper import HeaterHalMapper
from ..netlist import get_signal, section


class HeaterWebguiMapper:
    """`net` lines binding one heater's setpoint/reading onto `webgui.*`."""

    # @intent:INT-0312 One heater/extruder tool's setpoint/reading/fan
    @staticmethod
    def connect(heater: Tool) -> None:
        heater_id = heater.id
        suffix = heater_id.replace("heater", "", 1)
        section(f"# Heater: {heater_id}")
        get_signal(f"{heater_id}-SP").write(f"webgui.target-temperature{suffix}")
        if heater.sensor:
            get_signal(f"{heater.sensor}-PV").read(f"webgui.{heater.sensor}")

    # @intent:INT-0312 One heater/extruder tool's setpoint/reading/fan
    @staticmethod
    def connect_pid_tune(heater: Tool) -> None:
        """``webgui_connections.hal``: the PID_CALIBRATE relay pins of a PID
        heater (machine.hal's ``tune-<id>`` / ``tune-ok-<id>``)."""
        if HeaterHalMapper.control(heater) != "pid":
            return
        heater_id = heater.id
        section(f"# PID_CALIBRATE: {heater_id}")
        get_signal(f"{heater_id}-tune-enable").write(f"webgui.tune-{heater_id}-enable").read(f"tune-ok-{heater_id}.in0")
        get_signal(f"{heater_id}-tune-duty").write(f"webgui.tune-{heater_id}-duty").read(f"tune-{heater_id}.in1")


__all__ = ["HeaterWebguiMapper"]
