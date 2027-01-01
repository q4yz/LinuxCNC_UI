"""A temperature sensor -> ``webgui_connections.hal``: the reading onto
``webgui.<id>`` (and a ``type: hal`` pin onto its signal)."""
from __future__ import annotations

from models.machineconfig.HardwareJsonModels import TemperatureSensor

from .TemperatureSensorHalMapper import TemperatureSensorHalMapper
from ..netlist import get_signal, section


class TemperatureSensorWebguiMapper:
    """`webgui_connections.hal` side: the reading onto ``webgui.<id>``."""

    # @intent:INT-0331 A temperature sensor -> webgui_connections.hal
    @staticmethod
    def connect(sensor: TemperatureSensor) -> None:
        sensor_id = sensor.id
        section(f"# Temperature sensor: {sensor_id}")
        signal = get_signal(TemperatureSensorHalMapper.sensor_signal(sensor))
        if TemperatureSensorHalMapper.is_hal_sensor(sensor.type) and "." in sensor.pin:
            signal = signal.write(sensor.pin)
        signal.read(f"webgui.{sensor_id}")


__all__ = ["TemperatureSensorWebguiMapper"]
