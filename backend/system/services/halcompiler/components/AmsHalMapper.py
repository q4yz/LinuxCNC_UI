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
* When ``buffer`` or ``feed_source`` is set, loads the realtime ``ams_feed``
  component (extruder high-water feed-forward, buffer trim, slow ratio
  adaptation, and buffer-limit pause) and wires it to ``io-<board>.follow.*``.
* Optional ``enable_output`` drives an external hardware E-stop wire from
  LinuxCNC's enable chain (``user-enable-out`` / ``estop-out``).
"""
from __future__ import annotations

from typing import AbstractSet, Mapping

from core import motion_io
from mappers.machineconfig import PinStringMapper
from models.machineconfig.HalFragmentModels import SERVO_THREAD, Addf, HalFragment, PinRequest, PinRole
from models.machineconfig.HardwareJsonModels import Ams, Estop, McuInfo

from ..mcus.IoBoardRouterMapper import IoBoardRouterMapper
from .EstopHalMapper import EstopHalMapper


class AmsHalMapper:
    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def has_feed_assist(ams: Ams | None) -> bool:
        return ams is not None and (ams.buffer is not None or ams.feed_source is not None)

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def to_fragment(
        ams: Ams | None,
        estop: Estop | None,
        mcus_by_id: Mapping[str, McuInfo],
        *,
        extruder_pos_signal: str | None = None,
        analog_input_ids: AbstractSet[str] = frozenset(),
    ) -> HalFragment:
        fragment = HalFragment()
        if ams is None:
            return fragment

        stop_signal = f"{ams.toolhead_sensor}-in"
        fragment.nets.append(
            f"net {stop_signal} => motion.digital-in-{motion_io.TOOLHEAD_SENSOR:02d}"
        )

        primary_board: str | None = None
        for slot in ams.slots:
            owner = f"ams_slot_{slot.index}"
            step_pin = PinStringMapper.from_string(slot.step_pin)
            if primary_board is None and step_pin.mcu_id:
                primary_board = IoBoardRouterMapper.component_name(step_pin.mcu_id)
            fragment.requests.append(PinRequest(
                signal=f"ams-slot-{slot.index}-step",
                role=PinRole.STEP,
                pin=step_pin,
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

        if AmsHalMapper.has_feed_assist(ams) and primary_board is not None:
            fragment.loadrt.extend([
                "loadrt ams_feed names=ams-feed",
                "loadrt or2 names=ams-pause-or",
            ])
            fragment.addf.extend([
                Addf("ams-feed", SERVO_THREAD, order=2),
                Addf("ams-pause-or", SERVO_THREAD, order=3),
            ])
            fragment.setp.extend([
                f"setp ams-feed.buffer-neutral {ams.buffer_neutral:g}",
                f"setp ams-feed.buffer-tension {ams.buffer_tension:g}",
                f"setp ams-feed.buffer-limit {ams.buffer_limit:g}",
                f"setp ams-feed.init-ratio {ams.feed_ratio:g}",
            ])
            fragment.nets.extend([
                f"net io-follow-enable motion.digital-out-{motion_io.FOLLOW_ENABLE:02d} => ams-feed.enable",
                f"net ams-feed-active ams-feed.active => {primary_board}.follow.enable",
                f"net ams-feed-target ams-feed.target-pos => {primary_board}.follow.target",
                f"net {primary_board}-disc-pause {primary_board}-disc-pause.out => ams-pause-or.in0",
                "net ams-buffer-fault ams-feed.buffer-fault => ams-pause-or.in1",
            ])
            if extruder_pos_signal:
                fragment.nets.append(f"net {extruder_pos_signal} => ams-feed.e-pos")
            if ams.buffer:
                fragment.setp.append("setp ams-feed.has-buffer 1")
                if ams.buffer in analog_input_ids:
                    fragment.nets.append(f"net {ams.buffer}-in => ams-feed.buffer")
                else:
                    fragment.loadrt.append("loadrt conv_bit_float names=ams-buf-conv")
                    fragment.addf.append(Addf("ams-buf-conv", SERVO_THREAD, order=1))
                    fragment.nets.extend([
                        f"net {ams.buffer}-in => ams-buf-conv.in",
                        "net ams-buf-float ams-buf-conv.out => ams-feed.buffer",
                    ])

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
