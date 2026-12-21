"""Neutral filament-unit state models and error types."""
from __future__ import annotations

from dataclasses import dataclass


class FilamentError(RuntimeError):
    """The filament unit rejected a command or reported an error."""

    def __init__(self, method: str, code: int | str, msg: str = "") -> None:
        super().__init__(f"AMS {method}: {msg or code} (code {code})")
        self.method, self.code, self.msg = method, code, msg


class FilamentTimeout(TimeoutError):
    """No answer from the filament unit in time."""


class FilamentUnavailable(RuntimeError):
    """The filament unit is not connected."""


@dataclass(frozen=True)
class FilamentUnitInfo:
    model: str
    firmware: str
    boot_firmware: str = ""
    slots: int = 4


@dataclass(frozen=True)
class SlotStatus:
    index: int
    #: "ready" (filament there), "empty", or what the unit reports
    status: str

    @property
    def has_filament(self) -> bool:
        return self.status == "ready"


@dataclass(frozen=True)
class FilamentUnitStatus:
    #: "ready" or "busy"
    status: str
    #: what it is busy with: "feeding", "unwinding", or ""
    action: str
    slots: tuple[SlotStatus, ...]

    @property
    def ready(self) -> bool:
        return self.status == "ready"


__all__ = [
    "FilamentError",
    "FilamentTimeout",
    "FilamentUnavailable",
    "FilamentUnitInfo",
    "FilamentUnitStatus",
    "SlotStatus",
]
