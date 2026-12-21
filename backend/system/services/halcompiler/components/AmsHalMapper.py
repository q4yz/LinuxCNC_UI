"""``[ams] enable_output`` -> :class:`HalFragment`: a host pin that follows
LinuxCNC's enable state (``iocontrol.0.user-enable-out``: TRUE out of
E-stop, FALSE in E-stop), wired to the AMS node's ``enable_input``. The
node stops and disables every motor while that input is low (protocol 2
``GATE``), so the AMS stands still in E-stop even when the backend hangs.

The output joins the signal that already carries LinuxCNC's enable state:
``user-enable-out`` on a Remora board (its link-enable chain), otherwise
``estop-out`` (written here unless ``[estop] out_pin`` writes it already).
"""
from __future__ import annotations

from typing import Mapping

from mappers.machineconfig import PinStringMapper
from models.machineconfig.HardwareJsonModels import Ace, Estop, McuInfo
from models.machineconfig.HalFragmentModels import HalFragment, PinRequest, PinRole

from .EstopHalMapper import EstopHalMapper


class AmsHalMapper:
    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def to_fragment(ace: Ace | None, estop: Estop | None, mcus_by_id: Mapping[str, McuInfo]) -> HalFragment:
        fragment = HalFragment()
        pin = ace.ams.enable_output if ace is not None and ace.ams is not None else None
        if not pin:
            return fragment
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
