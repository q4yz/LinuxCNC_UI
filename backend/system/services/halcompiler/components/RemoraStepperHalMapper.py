"""Joint + axis -> :class:`HalFragment`, class B (`.agent/component/mcu_spi_remora.md`).

Remora owns the motion: the board runs its own position loop off
`remora.joint.N.pos-cmd`, so there is no `stepgen` to size and no
`steplen`/`stepspace`/`dirhold`/`dirsetup` timing to set — that is the
entire reason this is a separate mapper from :class:`StepperHalMapper`
rather than a branch inside it (README § 2, "a joint's step_pin/dir_pin
mean structurally different things depending on class").

**Joint pins never become HAL nets.** `step_pin`/`dir_pin`/`enable_pin`
are firmware values — they go into the board's `config.txt` sidecar as
one `Stepgen` module per joint (`mcu_spi_remora.md` § 4), never a
`net`. This mapper reports them as :class:`FirmwareModuleRequest`
entries; the assembler aggregates them per MCU into the actual file.
Module shape verified against the real, working
`machine_config/example/ender3/config.txt` — `"Type": "Stepgen"`, a
`"Name"` field, and pins spelled with Remora's underscore convention
(`"PF_11"`, not Klipper's `"PF11"`) all come from that file, not from
generic Remora documentation.

The `remora.joint.N.enable` net, unlike class A's optional enable pin,
is unconditional — every joint in the reference config
(`machine_config/example/ender3/ender3.hal`) wires it, because the
board always owns an enable line for the module it just loaded.

Endstop wiring is resolved per **joint**, not once per axis — same
reasoning as :class:`StepperHalMapper` (a gantry axis's second motor
can declare its own, distinct switch; a joint with none of its own
falls back to its axis's, so a single-joint axis or a genuinely
shared-switch gantry behaves exactly as before). The signal is
endstop-id-named (so two axes/joints sharing one switch collapse onto
one writer) and targets `home-sw-in` **only**, same as the parport
reference machine. `3Dprinter.hal` additionally wires `neg-lim-sw-in`,
but on a real machine that is wrong: a home switch that is already
pressed at start-up (axis parked on it) reads as a tripped limit, and
LinuxCNC refuses to move off it — the machine faults before homing.
"""

from __future__ import annotations

from typing import Any, Mapping

from mappers.machineconfig import PinStringMapper, RemoraFirmwarePinMapper
from models.machineconfig.HardwareJsonModels import Axis, Endstop, Stepper
from models.machineconfig.HalFragmentModels import (
    FirmwareModuleRequest,
    HalFragment,
    PinRequest,
    PinRole,
)


class RemoraStepperHalMapper:
    """Per-axis HAL: position loop, home switch. No stepgen, no step/dir nets."""

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def to_fragment(
        axis: Axis,
        joints: list[Stepper],
        endstops_by_id: Mapping[str, Endstop],
        corexy_joints: frozenset[int] = frozenset(),
    ) -> HalFragment:
        """``corexy_joints``: joints whose ``pos-cmd`` / ``pos-fb`` go through
        another component instead of straight to ``remora.joint.N``:
        `CoreXyHalMapper`, or the extruder's flow stage
        (`ExtruderGuardHalMapper`)."""
        fragment = HalFragment()
        axis_endstop_id = axis.endstop
        requested_endstop_ids: set[str] = set()

        for joint in joints:
            RemoraStepperHalMapper._joint(fragment, joint, joint.joint_number in corexy_joints)
            endstop_id = joint.endstop or axis_endstop_id
            endstop = endstops_by_id.get(endstop_id) if endstop_id else None
            if endstop is None:
                continue
            n = joint.joint_number
            endstop_signal = f"{endstop.id}-sw"
            fragment.nets.append(
                f"net {endstop_signal} => joint.{n}.home-sw-in"
            )
            if endstop.id in requested_endstop_ids:
                continue
            requested_endstop_ids.add(endstop.id)
            fragment.requests.append(
                PinRequest(
                    signal=endstop_signal,
                    role=PinRole.ENDSTOP,
                    pin=PinStringMapper.from_string(endstop.pin),
                    owner=endstop.id,
                )
            )

        return fragment

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def _joint(fragment: HalFragment, joint: Stepper, corexy: bool = False) -> None:
        n = joint.joint_number

        fragment.setp.extend(
            [
                f"setp remora.joint.{n}.scale [JOINT_{n}]SCALE",
                f"setp remora.joint.{n}.maxaccel [JOINT_{n}]STEPGEN_MAXACCEL",
            ]
        )
        # Optional position-loop tuning — real, working values from
        # the reference config, not invented
        # (ender3.hal: `deadband` on joint 2, `pgain` on joint 3).
        # `deadband` there is a literal; `pgain` is an ini-var
        # reference, matching every gain elsewhere in this compiler
        # (heater PID) being re-tunable without regenerating the HAL.
        if joint.deadband is not None:
            fragment.setp.append(f"setp remora.joint.{n}.deadband {joint.deadband}")
        if joint.pgain is not None:
            fragment.setp.append(f"setp remora.joint.{n}.pgain [JOINT_{n}]PGAIN")
        if not corexy:
            fragment.nets.extend(
                [
                    f"net j{n}pos-cmd joint.{n}.motor-pos-cmd => remora.joint.{n}.pos-cmd",
                    f"net j{n}pos-fb remora.joint.{n}.pos-fb => joint.{n}.motor-pos-fb",
                ]
            )
        fragment.nets.append(f"net j{n}enable joint.{n}.amp-enable-out => remora.joint.{n}.enable")

        step_pin = joint.step_pin
        if not step_pin:
            return
        joint_id = joint.id
        parsed = PinStringMapper.from_string(step_pin)
        module: dict[str, Any] = {
            "Name": joint_id,
            "Thread": "Base",
            # "Stepgen", not "Stepper" — the real reference config
            # (machine_config/example/ender3/config.txt) is the ground
            # truth for every key/value in this module, verified
            # against actual working firmware, not generic examples.
            "Type": "Stepgen",
            "Comment": f"{joint_id} step generator",
            "Joint Number": n,
            "Step Pin": RemoraFirmwarePinMapper.to_firmware_pin(parsed.pin_id),
        }
        for raw, key in ((joint.dir_pin, "Direction Pin"), (joint.enable_pin, "Enable Pin")):
            if not raw:
                continue
            pin = PinStringMapper.from_string(raw)
            firmware_pin = RemoraFirmwarePinMapper.to_firmware_pin(pin.pin_id)
            # No leading `!` for an inverted pin — confirmed against
            # real Remora hardware, where the firmware's config.txt
            # parser does not recognise it as a modifier and writing
            # it breaks the pin (see RemoraRouterMapper's own note on
            # the same finding for "Digital Pin" modules).
            module[key] = firmware_pin
        fragment.firmware_modules.append(FirmwareModuleRequest(mcu_id=parsed.mcu_id, module=module))


__all__ = ["RemoraStepperHalMapper"]
