"""One heater/extruder tool's setpoint/reading/fan -> `webgui_connections.hal`.

The other half of `HeaterHalMapper`'s own deferred UI-bindings pass —
see `SpindleWebguiMapper` for why this is a separate file rather than
more `machine.hal` content. Pin names come straight from
`common/mappers/tools/HeaterMapper.py::from_dict_to_HeaterPins`:

* `webgui.target-temperature<suffix>`, `suffix = id.replace("heater", "")`
  — a **write**: the operator's target reaches `<id>-SP`, the signal
  `HeaterHalMapper`'s PID/watermark loop already reads as its `.SP`/
  `.in1` input but that nothing writes today (a real gap — the loop
  has no setpoint source at all without this line).
* `webgui.<sensor_id>` — a **read**: the sensor's `-PV` signal
  (already written by the MCU router) gains webgui as a second reader,
  same pin a heater and its sensor entity always share (`heater.md`
  § 2 — "one thermistor, one HAL pin, addressed the same way whether
  or not a heater claims it").

A heater's referenced fan (``tools[].fan``) does NOT get its binding
here — every ``kind: "part"`` fan (a real declared one, or a heater's
own auto-derived placeholder) is uniform now, so `FanWebguiMapper`
covers all of them the same way regardless of whether a heater
happens to reference one (`.agent/component/fan.md`).
"""

from __future__ import annotations

from models.machineconfig.HardwareJsonModels import Tool

from .HeaterHalMapper import HeaterHalMapper
from ..netlist import get_signal, section


class HeaterWebguiMapper:
    """`net` lines binding one heater's setpoint/reading onto `webgui.*`."""

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def connect(heater: Tool) -> None:
        heater_id = heater.id
        suffix = heater_id.replace("heater", "", 1)
        section(f"# Heater: {heater_id}")
        get_signal(f"{heater_id}-SP").write(f"webgui.target-temperature{suffix}")
        if heater.sensor:
            get_signal(f"{heater.sensor}-PV").read(f"webgui.{heater.sensor}")

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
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
