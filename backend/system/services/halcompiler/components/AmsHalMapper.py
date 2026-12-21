"""``[ams]`` / ``[ams_slot <n>]`` -> :class:`HalFragment`:

* Every slot's feed motor (``step_pin``, ``dir_pin``, optional ``enable_pin``)
  routes through its MCU's router (``IoBoardRouterMapper``) as ordinary
  ``PinRole.STEP`` / ``DIR`` / ``ENABLE`` requests with motor metadata
  ``(motor_id, steps_per_mm, accel, stop_signal)``.
* Every slot's optional ``sensor_pin`` routes as ``PinRole.DIGITAL_IN``
  (signal ``ams-slot-<n>-sensor``).
* The ``toolhead_sensor`` input signal (``<toolhead_sensor>-in``) is netted
  into ``motion.digital-in-11`` (``motion_io.TOOLHEAD_SENSOR``) so NGC
  subroutines can check filament presence directly with ``M66``.
* Optional ``enable_output`` drives an external hardware E-stop wire from
  LinuxCNC's enable chain (``user-enable-out`` / ``estop-out``).
"""
from __future__ import annotations

from typing import Mapping

from core import motion_io
from mappers.machineconfig import PinStringMapper
from models.machineconfig.HalFragmentModels import HalFragment, PinRequest, PinRole
from models.machineconfig.HardwareJsonModels import Ams, Estop, McuInfo

from .EstopHalMapper import EstopHalMapper


class AmsHalMapper:
    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def to_fragment(ams: Ams | None, estop: Estop | None, mcus_by_id: Mapping[str, McuInfo]) -> HalFragment:
        fragment = HalFragment()
        if ams is None:
            return fragment

        stop_signal = f"{ams.toolhead_sensor}-in"
        fragment.nets.append(
            f"net {stop_signal} => motion.digital-in-{motion_io.TOOLHEAD_SENSOR:02d}"
        )

        for slot in ams.slots:
            owner = f"ams_slot_{slot.index}"
            fragment.requests.append(PinRequest(
                signal=f"ams-slot-{slot.index}-step",
                role=PinRole.STEP,
                pin=PinStringMapper.from_string(slot.step_pin),
                owner=owner,
                motor=(slot.index, slot.steps_per_mm, ams.accel, stop_signal),
            ))
            fragment.requests.append(PinRequest(
                signal=f"ams-slot-{slot.index}-dir",
                role=PinRole.DIR,
                pin=PinStringMapper.from_string(slot.dir_pin),
                owner=owner,
            ))
            if slot.enable_pin:
                fragment.requests.append(PinRequest(
                    signal=f"ams-slot-{slot.index}-enable",
                    role=PinRole.ENABLE,
                    pin=PinStringMapper.from_string(slot.enable_pin),
                    owner=owner,
                ))
            if slot.sensor_pin:
                fragment.requests.append(PinRequest(
                    signal=f"ams-slot-{slot.index}-sensor",
                    role=PinRole.DIGITAL_IN,
                    pin=PinStringMapper.from_string(slot.sensor_pin),
                    owner=owner,
                ))

        if ams.enable_output:
            pin = ams.enable_output
            owns_chain = EstopHalMapper._owns_iocontrol_chain(pin, mcus_by_id)
            if owns_chain and estop is not None and estop.out_pin:
                raise ValueError(
                    "[ams] enable_output and [estop] out_pin both follow the machine's enable state on a board "
                    "without a Remora link: wire both from one pin, or drop one of them")
            fragment.requests.append(PinRequest(
                signal="estop-out" if owns_chain else "user-enable-out",
                role=PinRole.DIGITAL_OUT,
                pin=PinStringMapper.from_string(pin),
                owner="ams",
            ))
            if owns_chain:
                fragment.nets.append("net estop-out <= iocontrol.0.user-enable-out")
        return fragment


__all__ = ["AmsHalMapper"]
