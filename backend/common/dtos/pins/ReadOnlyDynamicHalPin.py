from dataclasses import dataclass
from typing import Optional, TypeVar

from dtos.pins.HalPin import HalPin, HalDataType, HalDirection
from hardware import hal
from hardware.Connection import read_hal_pin

T = TypeVar('T')

@dataclass(frozen=True, slots=True)
class ReadOnlyDynamicHalPin(HalPin[T]):
    """A dynamic HAL signal name that can only be read, not written."""
    pin: str
    hal_type: HalDataType
    description: str

    def __post_init__(self):
        self.check_and_register(self.pin, self.hal_type, hal.HAL_IN)

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    def get_value(self) -> Optional[T]:
        return read_hal_pin(f"{HalPin._component_name}.{self.pin}")

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    def set_value(self, value: T) -> None:
        raise PermissionError(f"Operation not allowed: {self.__class__.__name__} is read-only.")

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    def get_doc_string(self) -> str:
        return  f"{self.hal_type.value}-OUT : {self.description}"

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    def get_direction(self) -> HalDirection:
        return HalDirection.OUT

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    def get_pin_name(self) -> str:
        return self.pin