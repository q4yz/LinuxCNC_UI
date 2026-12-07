from dataclasses import dataclass
from typing import Any

from dtos.pins.HalPin import HalPin, HalDirection


@dataclass(frozen=True, slots=True)
class UnconnectedHalPin(HalPin[Any]):
    """Represents a pin that is intentionally left blank."""


    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    def get_value(self) -> None:
        return None

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    def get_doc_string(self) -> str:
        return f"None-Unconnected-Dummy-Pin : Should be overridden by real pins"

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    def get_direction(self) -> HalDirection:
        return None

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    def get_pin_name(self) -> str:
        return "unconnected"
