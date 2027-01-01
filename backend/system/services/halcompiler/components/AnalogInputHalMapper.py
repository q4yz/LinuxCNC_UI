"""``[analog_input NAME]`` -> :class:`HalFragment`."""
from __future__ import annotations

from mappers.machineconfig import PinStringMapper
from models.machineconfig.HalFragmentModels import HalFragment, PinRequest, PinRole
from models.machineconfig.HardwareJsonModels import AnalogInput


class AnalogInputHalMapper:
    # @intent:INT-0299 [analog_input NAME] -> :class:HalFragment
    @staticmethod
    def to_fragment(analog_in: AnalogInput) -> HalFragment:
        return HalFragment(
            requests=[
                PinRequest(
                    signal=f"{analog_in.id}-in",
                    role=PinRole.ANALOG_IN,
                    pin=PinStringMapper.from_string(analog_in.pin),
                    owner=analog_in.id,
                    sensor_type="analog_in",
                    analog_in=(analog_in.scale, analog_in.offset, analog_in.update_hz),
                )
            ]
        )


__all__ = ["AnalogInputHalMapper"]
