"""STM32 GPIO name -> the underscored spelling Remora's `config.txt` expects."""

from __future__ import annotations

import re

_STM32_PIN = re.compile(r"^(P[A-Za-z])(\d+)$")


class RemoraFirmwarePinMapper:
    """Converts one pin id to Remora's `config.txt` spelling."""

    # @intent:INT-0176 STM32 GPIO name -> the underscored spelling Remora's config.txt
    @staticmethod
    def to_firmware_pin(pin_id: str) -> str:
        """`"PF13"` -> `"PF_13"`. Anything not matching that shape
        (already underscored, or not an STM32 port pin at all) is
        returned unchanged rather than mangled — a router that hands
        this a non-STM32 pin id has bigger problems than formatting."""
        match = _STM32_PIN.match(pin_id)
        if not match:
            return pin_id
        port, number = match.groups()
        return f"{port}_{number}"


__all__ = ["RemoraFirmwarePinMapper"]
