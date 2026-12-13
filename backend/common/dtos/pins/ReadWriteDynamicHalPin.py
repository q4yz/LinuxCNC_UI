from dataclasses import dataclass
from typing import TypeVar, Optional

from dtos.pins.HalPin import HalComponentConnection, HalDataType, HalPin, logger, HalDirection

from hardware.Connection import read_hal_pin, hal

T = TypeVar('T')

@dataclass(frozen=True, slots=True)
class ReadWriteDynamicHalPin(HalPin[T]):
    """A dynamic HAL signal name to be connected."""
    pin: str
    hal_type: HalDataType
    description: str

    def __post_init__(self):
        self.check_and_register(self.pin, self.hal_type, hal.HAL_OUT)


    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    def get_value(self) -> Optional[T]:
        return read_hal_pin(f"{HalPin._component_name}.{self.pin}")

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    def set_value(self, value: T) -> None:
        full_pin_name = f"{HalPin._component_name}.{self.pin}"

        try:
            HalComponentConnection.write(self.pin, value)
            logger.debug("HAL write native -> %s = %s", full_pin_name, value)
        except RuntimeError:
            logger.error("Cannot set %s: HAL component not initialized. Did you call HalPin.initialize_component()?",
                         full_pin_name)
        except Exception as e:
            logger.error("Failed to write native HAL pin '%s': %s", full_pin_name, e)

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    def get_doc_string(self) -> str:
        return f"{self.hal_type.value}-IN : {self.description}"

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    def get_direction(self) -> HalDirection:
        return HalDirection.IN

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    def get_pin_name(self) -> str:
        return self.pin