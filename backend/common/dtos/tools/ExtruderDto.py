from dataclasses import dataclass
from typing import Optional
from dtos.pins.HalPin import HalPin
from dtos.pins.UnconnectedHalPin import UnconnectedHalPin
from dtos.tools.HeaterDto import HeaterPins, HeaterStateDTO, HeaterSettingsDTO


@dataclass(frozen=True, slots=True)
class ExtruderPins:
    id: str
    heater: HeaterPins
    position: HalPin[float] = UnconnectedHalPin()

@dataclass(frozen=True, slots=True)
class ExtruderStateDTO:
    id: str
    heater: Optional[HeaterStateDTO]
    position: float = 0.0

@dataclass(frozen=True, slots=True)
class ExtruderSettingsDTO:
    """Payload for commanding the extruder to a new state.

    ``heater`` is optional: ``None`` means the caller chose
    ``heater_action="noop"`` and the dispatch must skip the heater
    target write. A non-None value drives the heater to the new
    target before the move. ``speed`` (feed-rate, mm/minute) is
    embedded in the G-code string the service dispatches so the
    caller doesn't have to drive a second pin.
    """
    id: str
    heater: Optional[HeaterSettingsDTO]
    relative_distance: float = 0.0
    speed: int = 0