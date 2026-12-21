"""``[ams]`` -> `webgui_connections.hal`: the tool change's handshake
between ``ams_change.ngc`` (motion I/O) and the machine backend
(``webgui.ams-*``), see ``core.filament_contract``."""
from __future__ import annotations

from core import filament_contract as c


class AmsWebguiMapper:
    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def to_lines() -> list[str]:
        return [
            "# AMS tool change (M640): NGC <-> machine backend",
            f"net ams-request motion.digital-out-{c.REQUEST_DOUT:02d} => webgui.{c.PIN_REQUEST}",
            f"net ams-slot motion.analog-out-{c.SLOT_AOUT:02d} => webgui.{c.PIN_SLOT}",
            f"net ams-op motion.analog-out-{c.OP_AOUT:02d} => webgui.{c.PIN_OP}",
            f"net ams-done webgui.{c.PIN_DONE} => motion.digital-in-{c.DONE_DIN:02d}",
            f"net ams-error webgui.{c.PIN_ERROR} => motion.digital-in-{c.ERROR_DIN:02d}",
            "# the unit moves only out of E-stop with the machine on",
            f"net ams-enable {c.ENABLE_SOURCE} => webgui.{c.PIN_ENABLE}",
            "",
        ]


__all__ = ["AmsWebguiMapper"]
