"""``[adxl345] cs_pin: <node>:PB12`` -> the ADXL345 of a CAN node
(Remora-m8p ``CAN_PROTOCOL.md`` § Accelerometer)."""
from __future__ import annotations

from mappers.machineconfig import PinStringMapper
from models.machineconfig.HardwareJsonModels import Adxl345
from models.machineconfig.HalFragmentModels import SERVO_THREAD, Addf, HalFragment, PinRequest, PinRole
from ..netlist import get_signal

SIGNAL = "adxl345"
SAMPLER = "sampler.0"
#: Samples the sampler's FIFO holds: 4 s at 1 kHz between two reads.
SAMPLER_DEPTH = 4000


# @intent:INT-0295 [adxl345] cs_pin
def _bare(pin: str | None) -> str | None:
    return PinStringMapper.from_string(pin).pin_id if pin else None


class Adxl345HalMapper:
    # @intent:INT-0295 [adxl345] cs_pin
    @staticmethod
    def on_node(adxl: Adxl345 | None) -> bool:
        """The accelerometer sits on a CAN node (``cs_pin``), not the host's SPI."""
        return adxl is not None and bool(adxl.cs_pin)

    # @intent:INT-0295 [adxl345] cs_pin
    @staticmethod
    def to_fragment(adxl: Adxl345 | None) -> HalFragment:
        fragment = HalFragment()
        if adxl is None or not adxl.cs_pin:
            return fragment
        fragment.requests.append(PinRequest(
            signal=SIGNAL,
            role=PinRole.ACCEL,
            pin=PinStringMapper.from_string(adxl.cs_pin),
            owner="adxl345",
            accel=(adxl.axes_map, adxl.rate, _bare(adxl.sclk_pin), _bare(adxl.mosi_pin), _bare(adxl.miso_pin)),
        ))
        fragment.loadrt.append(f"loadrt sampler depth={SAMPLER_DEPTH} cfg=ff")
        fragment.addf.append(Addf(SAMPLER, SERVO_THREAD, order=2))
        get_signal(f"{SIGNAL}-x").read(f"{SAMPLER}.pin.0")
        get_signal(f"{SIGNAL}-y").read(f"{SAMPLER}.pin.1")
        return fragment


__all__ = ["Adxl345HalMapper", "SAMPLER", "SAMPLER_DEPTH", "SIGNAL"]
