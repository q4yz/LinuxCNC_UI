import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional, TypeVar, Generic, ClassVar

from hardware import hal


T = TypeVar('T')

logger = logging.getLogger(__name__)


class HalDirection(Enum):
    IN = "in"
    OUT = "out"

class HalDataType(Enum):
    """Domain-level representation of LinuxCNC HAL pin data types."""
    BIT = "BIT"
    FLOAT = "FLOAT"
    S32 = "S32"
    U32 = "U32"

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    def to_hal_constant(self) -> int:
        """Translates the enum to the actual C-extension constant."""
        if self == HalDataType.BIT: return hal.HAL_BIT
        if self == HalDataType.FLOAT: return hal.HAL_FLOAT
        if self == HalDataType.S32: return hal.HAL_S32
        if self == HalDataType.U32: return hal.HAL_U32
        raise ValueError(f"Unknown HAL data type: {self}")


class HalPin(ABC, Generic[T]):
    """Base interface for all HAL properties."""
    _component_name: str = "webgui"
    _comp_instance: Any = None
    _registered_pins: ClassVar[set[str]] = set()
    _pending_pins: ClassVar[list[tuple[str, int, int]]] = []

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    @classmethod
    def initialize_component(cls) -> None:
        """
        Initialize the HAL component, create all queued pins, and lock it.
        Call this ONCE in your FastAPI lifespan.
        """
        if cls._comp_instance is not None:
            return

        cls._comp_instance = hal.component(cls._component_name)
        logger.info("HAL Component '%s' initialized.", cls._component_name)

        for pin_name, hal_type, hal_dir in cls._pending_pins:
            cls._comp_instance.newpin(pin_name, hal_type, hal_dir)
            logger.debug("Created pin: %s.%s", cls._component_name, pin_name)

        cls._comp_instance.ready()
        logger.info("HAL Component '%s' is ready with %d pins.", cls._component_name, len(cls._pending_pins))

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    @classmethod
    def shutdown_component(cls) -> None:
        """Remove the HAL component on shutdown (idempotent).

        LinuxCNC stops this process with ``halcmd unloadusr`` and then
        waits for the ``webgui`` component to disappear; exiting it
        explicitly makes that immediate instead of relying on the
        interpreter's teardown order.
        """
        comp = cls._comp_instance
        if comp is None:
            return
        cls._comp_instance = None
        exit_fn = getattr(comp, "exit", None)
        if callable(exit_fn):
            try:
                exit_fn()
                logger.info("HAL Component '%s' exited.", cls._component_name)
            except Exception as exc:  # noqa: BLE001 - shutdown must continue
                logger.warning("HAL Component '%s' exit failed: %s", cls._component_name, exc)

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    @classmethod
    def check_and_register(cls, pin_name: str, hal_type: Optional[HalDataType] = None, hal_dir: Optional[int] = None) -> None:
        """Registers a pin name. If it's dynamic, queues it for creation."""
        if not pin_name:
            return

        if pin_name in cls._registered_pins:
            logger.warning("HAL Pin double registration detected for pin: '%s'", pin_name)
            return

        cls._registered_pins.add(pin_name)

        if hal_type is not None and hal_dir is not None:
            cls._pending_pins.append((pin_name, hal_type.to_hal_constant(), hal_dir))



    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    @abstractmethod
    def get_value(self) -> Optional[T]:
        """Returns the value (static or read from HAL), strictly typed."""
        pass

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    def set_value(self, value: T) -> None:
        raise NotImplementedError(f"{self.__class__.__name__} is read-only and cannot be set.")

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    @abstractmethod
    def get_doc_string(self) -> str:
        pass

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    @abstractmethod
    def get_direction(self) -> str:
        pass

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    @abstractmethod
    def get_pin_name(self) -> str:
        pass

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    def get_comp_name(self) -> str:
        return self._component_name


class HalComponentConnection:
    """Single choke point for writing a pin on the shared HAL
    component instance (``HalPin._comp_instance``) — mirrors
    ``_LazyChannel``'s role for NML channels
    (``hardware.Connection``): every ``HalPin`` subclass that writes
    routes through here instead of indexing ``_comp_instance``
    directly.

    No lock today — different features write different pins from
    different call sites (estop's pulse, Pause & Inspect, spindle
    override, heater setpoints), so a same-pin concurrent write is a
    narrow UI-debounce concern, not a HAL-API thread-safety one (see
    the connection-reliability audit that also produced the
    ``command`` channel's lock and ``stat``/``error_channel``'s
    per-thread instances in ``hardware.Connection``). Funneling every
    write through this one object means a lock can be added here
    later, if real evidence of contention ever shows up, without
    touching every ``HalPin`` subclass again.
    """

    # @intent:INT-0040 HAL pins are typed DTOs; every write goes through one component connection
    @staticmethod
    def write(pin: str, value: Any) -> None:
        """Write ``value`` to ``pin`` on the shared component instance.

        Raises ``RuntimeError`` if the component hasn't been
        initialized yet (``HalPin.initialize_component()`` never
        called) — callers translate that into their own
        logged-and-swallowed contract.
        """
        comp = HalPin._comp_instance
        if comp is None:
            raise RuntimeError(
                f"HAL component '{HalPin._component_name}' not initialized. "
                "Did you call HalPin.initialize_component()?"
            )
        comp[pin] = value









