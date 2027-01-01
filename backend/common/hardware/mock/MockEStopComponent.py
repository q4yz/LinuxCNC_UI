"""Mock HAL component for the critical E-Stop pin."""
from typing import Any, Optional

from hardware.mock.tools.MockComponent import MockComponent


class MockEStopComponent(MockComponent):
    """Trigger-on-truthy mock for the ``webgui.estop`` pin.

    Subscribes to ``webgui.estop`` exclusively. Any other pin name
    is ignored (returns ``False`` from ``set_pin``) so unrelated
    writes don't accidentally engage the E-Stop.
    """

    PIN_NAME = "webgui.estop"
    COMPONENT_ID = "estop"

    def __init__(self, state_machine):
        # ``HalMock.register_component`` dedups by ``getattr(c, 'id')``;
        # every always-on component needs a stable id.
        self.id = self.COMPONENT_ID
        self._state_machine = state_machine

    # @intent:INT-0149 Mock HAL component for the critical E-Stop pin
    def read_pin(self, pin_name: str) -> Optional[Any]:
        if pin_name == self.PIN_NAME:
            return int(getattr(self._state_machine, "estop", 0))
        return None

    # @intent:INT-0149 Mock HAL component for the critical E-Stop pin
    def set_pin(self, pin_name: str, value: Any) -> bool:
        if pin_name != self.PIN_NAME:
            return False
        if value:
            self._state_machine.trigger_estop()
        return True

    # @intent:INT-0149 Mock HAL component for the critical E-Stop pin
    def update(self, hal, nml, delta_time: float) -> None:
        # No physics — the state machine owns the ESTOP lifecycle.
        # Calling ``trigger_estop`` on a 1-write is enough; the
        # tick loop has nothing to integrate.
        pass
