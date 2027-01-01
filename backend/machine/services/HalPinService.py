"""The lifecycle every service with ``webgui.*`` HAL pins follows."""
from __future__ import annotations

from abc import ABC, abstractmethod


class HalPinService(ABC):
    # @intent:INT-0050 The machine backend creates every webgui HAL pin before ready(), then writes start values
    @abstractmethod
    def preload_hal_pins(self) -> None:
        """Queue this service's pins (create the ``HalPin`` objects). No writes."""

    # @intent:INT-0050 The machine backend creates every webgui HAL pin before ready(), then writes start values
    def apply_initial(self) -> None:
        """Write the start values (after ``HalPin.initialize_component``). Default: none."""


__all__ = ["HalPinService"]
