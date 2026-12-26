"""The ``webgui`` side of the realtime jog guard (``JogGuardHalMapper``).

A continuous jog runs until it is stopped, and both the stop button and the
keep-alive watchdog need this process and ``milltask``. The guard needs
neither: while ``jog-active`` is set, HAL stops the jog when
``jog-heartbeat`` has not changed for 0.5 s or ``jog-halt`` is set.

``jog-heartbeat`` changes only when a keep-alive arrives from the browser,
never from a timer here: whatever hangs in between, the jog stops.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

from dtos.pins.HalPin import HalDataType, HalPin
from dtos.pins.ReadWriteDynamicHalPin import ReadWriteDynamicHalPin
from hardware import HAS_HAL
from hardware.Connection import read_hal_pin
from services.HalPinService import HalPinService

logger = logging.getLogger("backend.jog_guard")


@dataclass(frozen=True, slots=True)
class JogGuardPins:
    active: HalPin[bool]
    heartbeat: HalPin[bool]
    halt: HalPin[bool]


class JogGuard(HalPinService):
    """Not locked: ``JogService`` calls it under its own lock."""

    def __init__(self) -> None:
        self._pins: Optional[JogGuardPins] = None
        self._beat = False

    # @intent:INT-0114 A realtime HAL guard stops a continuous jog without the backend or milltask
    def preload_hal_pins(self) -> None:
        self._pins = JogGuardPins(
            active=ReadWriteDynamicHalPin("jog-active", HalDataType.BIT, "a continuous jog runs"),
            heartbeat=ReadWriteDynamicHalPin("jog-heartbeat", HalDataType.BIT, "changes with each jog keep-alive"),
            halt=ReadWriteDynamicHalPin("jog-halt", HalDataType.BIT, "stop the jog now"),
        )

    # @intent:INT-0114 A realtime HAL guard stops a continuous jog without the backend or milltask
    def apply_initial(self) -> None:
        if HAS_HAL and read_hal_pin("jog-guard-alive.out") is None:
            logger.warning(
                "This machine's HAL has no jog guard: a hanging LinuxCNC or UI cannot stop a jog. "
                "Generate the machine again and restart LinuxCNC.")

    # @intent:INT-0114 A realtime HAL guard stops a continuous jog without the backend or milltask
    def arm(self) -> None:
        """Before a continuous jog is sent."""
        if self._pins is not None:
            self.beat()
            self._pins.halt.set_value(False)
            self._pins.active.set_value(True)

    # @intent:INT-0114 A realtime HAL guard stops a continuous jog without the backend or milltask
    def beat(self) -> None:
        if self._pins is not None:
            self._beat = not self._beat
            self._pins.heartbeat.set_value(self._beat)

    # @intent:INT-0114 A realtime HAL guard stops a continuous jog without the backend or milltask
    def halt(self) -> None:
        """Stop in HAL, now. Holds until :meth:`release` or :meth:`arm`."""
        if self._pins is not None:
            self._pins.halt.set_value(True)

    # @intent:INT-0114 A realtime HAL guard stops a continuous jog without the backend or milltask
    def release(self) -> None:
        """LinuxCNC confirmed that no jog runs."""
        if self._pins is not None:
            self._pins.active.set_value(False)
            self._pins.halt.set_value(False)


_SERVICE_INSTANCE: JogGuard | None = None


# @intent:INT-0114 A realtime HAL guard stops a continuous jog without the backend or milltask
def get_jog_guard() -> JogGuard:
    global _SERVICE_INSTANCE
    if _SERVICE_INSTANCE is None:
        _SERVICE_INSTANCE = JogGuard()
    return _SERVICE_INSTANCE


__all__ = ["JogGuard", "JogGuardPins", "get_jog_guard"]
