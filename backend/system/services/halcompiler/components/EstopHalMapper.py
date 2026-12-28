"""The `[estop]` component's physical chain -> :class:`HalFragment`
(`.agent/component/estop.md`)."""

from __future__ import annotations

from typing import Mapping

from mappers.machineconfig import PinStringMapper
from models.machineconfig.HardwareJsonModels import Estop, McuInfo
from models.machineconfig.HalFragmentModels import SERVO_THREAD, Addf, HalFragment, PinRequest, PinRole
from models.machineconfig.PinModels import CapabilityClass

from ..mcus.RemoraCanMapper import RemoraCanMapper
from ..netlist import get_signal


class EstopHalMapper:
    """The `[estop]` component's optional physical E-stop chain."""

    # @intent:INT-0305 The [estop] component's physical chain -> :class:HalFragment
    @staticmethod
    def to_fragment(
        estop: Estop | None, mcus_by_id: Mapping[str, McuInfo]
    ) -> HalFragment:
        fragment = HalFragment()
        if estop is None:
            return fragment
        if estop.fault_pin:
            EstopHalMapper._fault_chain(fragment, estop.fault_pin, mcus_by_id)
        if estop.out_pin:
            EstopHalMapper._out_chain(fragment, estop.out_pin, mcus_by_id)

        return fragment

    # -- physical chain ----------------------------------------------------- #

    # @intent:INT-0305 The [estop] component's physical chain -> :class:HalFragment
    @staticmethod
    def _fault_chain(
        fragment: HalFragment, fault_pin: str, mcus_by_id: Mapping[str, McuInfo]
    ) -> None:
        fragment.requests.append(
            PinRequest(
                signal="estop-fault",
                role=PinRole.DIGITAL_IN,
                pin=PinStringMapper.from_string(fault_pin),
                owner="estop",
            )
        )
        if not EstopHalMapper._owns_iocontrol_chain(fault_pin, mcus_by_id):
            return
        fragment.loadrt.append("loadrt estop_latch")
        fragment.addf.append(Addf("estop-latch.0", SERVO_THREAD, order=1))
        get_signal("estop-fault").read("estop-latch.0.fault-in")
        get_signal("estop-reset").write("iocontrol.0.user-request-enable").read("estop-latch.0.reset")
        get_signal("estop-ext").write("estop-latch.0.ok-out").read("iocontrol.0.emc-enable-in")

    # @intent:INT-0305 The [estop] component's physical chain -> :class:HalFragment
    @staticmethod
    def _out_chain(
        fragment: HalFragment,
        out_pin: str,
        mcus_by_id: Mapping[str, McuInfo],
    ) -> None:
        # A Remora board already puts iocontrol.0.user-enable-out on its
        # own `user-enable-out` signal (link enable) and a HAL pin can sit
        # on one signal only — so the output joins that signal there.
        owns_chain = EstopHalMapper._owns_iocontrol_chain(out_pin, mcus_by_id)
        fragment.requests.append(
            PinRequest(
                signal="estop-out" if owns_chain else "user-enable-out",
                role=PinRole.DIGITAL_OUT,
                pin=PinStringMapper.from_string(out_pin),
                owner="estop",
            )
        )
        if owns_chain:
            get_signal("estop-out").write("iocontrol.0.user-enable-out")

    # @intent:INT-0305 The [estop] component's physical chain -> :class:HalFragment
    @staticmethod
    def _owns_iocontrol_chain(
        pin_string: str, mcus_by_id: Mapping[str, McuInfo]
    ) -> bool:
        """False when the MCU this pin targets already claims
        `iocontrol.0`'s enable chain for its own link-health wiring.
        A CAN node's pin counts as its hub's — it routes through it."""
        mcu_id = PinStringMapper.from_string(pin_string).mcu_id
        mcu = mcus_by_id.get(mcu_id)
        if mcu is not None and RemoraCanMapper.is_node(mcu.connection):
            mcu = mcus_by_id.get(RemoraCanMapper.hub_of(mcu, mcus_by_id) or "")
        connection = mcu.connection if mcu is not None else None
        return CapabilityClass.for_connection(connection) is not CapabilityClass.POSITION


__all__ = ["EstopHalMapper"]
