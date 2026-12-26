"""``[io_stepper <name>]`` -> :class:`HalFragment`: a motor on an
``[io_board]`` for macros. Its pins route as one ``STEP`` / ``DIR`` /
``ENABLE`` motor with its ``motor_id`` (``IoBoardRouterMapper`` wires the
command channel, the E-stop gate, abort and ``stop-ext``)."""
from __future__ import annotations

from mappers.machineconfig import PinStringMapper
from models.machineconfig.HalFragmentModels import HalFragment, PinRequest, PinRole
from models.machineconfig.HardwareJsonModels import IoStepperJson


class IoStepperHalMapper:
    # @intent:INT-0113 An [io_stepper] is a purpose-free motor that macros start, wait for and stop
    @staticmethod
    def to_fragment(motor: IoStepperJson) -> HalFragment:
        owner = f"io_stepper_{motor.id}"
        stop_signal = f"{motor.stop_sensor}-in" if motor.stop_sensor else ""
        fragment = HalFragment()
        for role, pin in ((PinRole.STEP, motor.step_pin), (PinRole.DIR, motor.dir_pin), (PinRole.ENABLE, motor.enable_pin)):
            if pin:
                fragment.requests.append(PinRequest(
                    signal=f"{owner}-{role.value}",
                    role=role,
                    pin=PinStringMapper.from_string(pin),
                    owner=owner,
                    motor=(motor.motor_id, motor.steps_per_unit, motor.accel, stop_signal) if role is PinRole.STEP else None,
                ))
        return fragment


__all__ = ["IoStepperHalMapper"]
