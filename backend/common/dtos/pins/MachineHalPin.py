from dataclasses import dataclass
from typing import Optional, TypeVar

from dtos.pins.HalPin import HalPin, HalDirection



T = TypeVar('T')

@dataclass(frozen=True, slots=True)
class MachineHalPin(HalPin[T]):
    """Is used for the visual ui editor not for pin registration"""
    value: T
    pin: Optional[str] = None
    component_name: str = ""
    description: str = ""
    direction: HalDirection = HalDirection.IN



    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    def get_value(self) -> Optional[T]:
        return self.value

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    def get_doc_string(self) -> str:
        return self.description

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    def get_direction(self) -> HalDirection:
        return self.direction

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    def get_comp_name(self) -> str:
        return self.component_name if self.component_name is not None else ""

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    def get_pin_name(self) -> str:
        return self.pin if self.pin is not None else ""

