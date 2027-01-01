"""Joint + axis -> :class:`HalFragment`, class B (`.agent/component/mcu_spi_remora.md`)."""

from __future__ import annotations

from typing import Any, Mapping

from mappers.machineconfig import PinStringMapper, RemoraFirmwarePinMapper
from models.machineconfig.HardwareJsonModels import Axis, Endstop, Stepper
from models.machineconfig.HalFragmentModels import FirmwareModuleRequest, HalFragment, PinRequest, PinRole
from ..netlist import get_signal


class RemoraStepperHalMapper:
    """Per-axis HAL: position loop, home switch. No stepgen, no step/dir nets."""

    # @intent:INT-0328 Joint + axis -> :class:HalFragment, class B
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
            get_signal(endstop_signal).read(f"joint.{n}.home-sw-in")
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

    # @intent:INT-0328 Joint + axis -> :class:HalFragment, class B
    @staticmethod
    def _joint(fragment: HalFragment, joint: Stepper, corexy: bool = False) -> None:
        n = joint.joint_number

        remora = f"remora.joint.{n}"
        fragment.set(remora, scale=f"[JOINT_{n}]SCALE", maxaccel=f"[JOINT_{n}]STEPGEN_MAXACCEL")
        # Optional position-loop tuning — real, working values from
        # the reference config, not invented
        # (ender3.hal: `deadband` on joint 2, `pgain` on joint 3).
        # `deadband` there is a literal; `pgain` is an ini-var
        # reference, matching every gain elsewhere in this compiler
        # (heater PID) being re-tunable without regenerating the HAL.
        if joint.deadband is not None:
            fragment.set(remora, deadband=joint.deadband)
        if joint.pgain is not None:
            fragment.set(remora, pgain=f"[JOINT_{n}]PGAIN")
        if not corexy:
            get_signal(f"j{n}pos-cmd").write(f"joint.{n}.motor-pos-cmd").read(f"{remora}.pos-cmd")
            get_signal(f"j{n}pos-fb").write(f"{remora}.pos-fb").read(f"joint.{n}.motor-pos-fb")
        get_signal(f"j{n}enable").write(f"joint.{n}.amp-enable-out").read(f"{remora}.enable")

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
