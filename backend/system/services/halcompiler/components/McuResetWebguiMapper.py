"""The UI's MCU reset -> `webgui_connections.hal`."""

from __future__ import annotations

from models.machineconfig.HardwareJsonModels import McuInfo

from mappers.mcu.McuMapper import McuMapper
from ..netlist import get_signal, section


class McuResetWebguiMapper:
    """`net` line binding `webgui.<id>-reset` onto `remora.PRU-reset`."""

    # @intent:INT-0319 The UI's MCU reset -> webgui_connections.hal
    @staticmethod
    def connect(mcu: McuInfo) -> None:
        # McuMapper's rule (shared with the runtime, which reads dicts)
        if not McuMapper.is_resettable(mcu.model_dump()):
            return
        signal = McuMapper.reset_pin_name(mcu.id)
        section(f"# MCU reset ({mcu.id})")
        get_signal(signal).write(f"webgui.{signal}").read("remora.PRU-reset")


__all__ = ["McuResetWebguiMapper"]
