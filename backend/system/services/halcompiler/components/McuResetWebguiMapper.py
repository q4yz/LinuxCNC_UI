"""The UI's MCU reset -> `webgui_connections.hal`.

`McuService.reset_mcus()` (machine backend) pulses
``webgui.<mcu_id>-reset`` True -> False for every resettable MCU (a
Remora board that declared a ``board_reset_pin``). This binds that pin to
the Remora driver's ``PRU-reset`` input — a plain passthrough net, the
same shape as the E-stop binding (`EstopWebguiMapper`).

Which MCUs qualify and the pin's name come from the runtime's own
`McuMapper`, so the compiler can never net a ``webgui.*`` pin the
runtime does not register (a HAL load error).
"""

from __future__ import annotations

from models.machineconfig.HardwareJsonModels import McuInfo

from mappers.mcu.McuMapper import McuMapper
from ..netlist import get_signal, section


class McuResetWebguiMapper:
    """`net` line binding `webgui.<id>-reset` onto `remora.PRU-reset`."""

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def connect(mcu: McuInfo) -> None:
        # McuMapper's rule (shared with the runtime, which reads dicts)
        if not McuMapper.is_resettable(mcu.model_dump()):
            return
        signal = McuMapper.reset_pin_name(mcu.id)
        section(f"# MCU reset ({mcu.id})")
        get_signal(signal).write(f"webgui.{signal}").read("remora.PRU-reset")


__all__ = ["McuResetWebguiMapper"]
