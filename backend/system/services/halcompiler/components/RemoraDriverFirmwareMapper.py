"""TMC2209 UART tuning -> a `config.txt` firmware module, per joint.

Firmware-only, like a joint's own `Stepgen` module
(`RemoraStepperHalMapper`) — TMC2209 UART configuration never touches
`machine.hal` at all. `machine_config/example/ender3/config.txt` is
the ground truth for every key here (verified against real, working
firmware, not generic Remora documentation):

```json
{
  "Name": "driver_stepper_x",
  "Thread": "On load",
  "Type": "TMC2209",
  "Comment": "X - Joint 0 TMC driver",
  "RX pin": "PC_6",
  "RSense": 0.11,
  "Current": 800,
  "Microsteps": 16,
  "Stealth chop": "on",
  "Stall sensitivity": 0
}
```

Two things worth flagging explicitly, because they contradict generic
Remora advice that doesn't hold for this actual firmware target:

* `"Stealth chop"` is the **string** `"on"`/`"off"`, not a JSON
  boolean — matches the reference file exactly.
* Only `"RX pin"` is present — no `"TX pin"`, no `"Address"`. This
  project's Remora build shares one UART pin for TX/RX (a common
  single-wire TMC2209 wiring) and doesn't use Modbus-style addressing.
"""

from __future__ import annotations

from typing import Mapping

from mappers.machineconfig import PinStringMapper, RemoraFirmwarePinMapper
from models.machineconfig.HardwareJsonModels import Driver, Stepper
from models.machineconfig.HalFragmentModels import FirmwareModuleRequest, HalFragment

#: `driver.sense_resistor`'s documented fallback — the value every
#: module in the reference config uses (a common TMC2209 breakout's
#: sense resistor), not yet a field a profile can override.
_DEFAULT_RSENSE = 0.11
#: `driver.run_current` is ingested in Klipper's native unit — amps
#: (`run_current: 0.8` in a `.cfg`). The reference config's `"Current"`
#: is milliamps (`800`), Remora's own convention — this is the one
#: unit conversion in this file; verify against real hardware before
#: trusting it on a machine you haven't tested.
_AMPS_TO_MILLIAMPS = 1000
_DEFAULT_RUN_CURRENT_A = 0.8
#: `"Stall sensitivity"` without ``[tmc2209 …] driver_SGTHRS`` (no
#: sensorless homing) — every module in the reference config uses this.
_DEFAULT_STALL_SENSITIVITY = 0
#: Klipper's usual value — only when neither the stepper nor the
#: driver section says (`microsteps` is required in Klipper).
_DEFAULT_MICROSTEPS = 16
#: TMC2209 internal oscillator (Hz), used to convert a velocity threshold
#: (mm/s) into the 20-bit ``TPWMTHRS`` register value.
_TMC2209_CLK_HZ = 12_000_000
#: Klipper's sentinel for "StealthChop at all speeds" (``TPWMTHRS = 0``).
_STEALTHCHOP_ALWAYS_THRESHOLD = 999_999
#: Default homing speed (mm/s) when a stepper with sensorless homing does
#: not declare ``homing_speed``; multiplied by ``_HOMING_TPWMTHRS_HEADROOM``
#: so homing stays in StealthChop while faster printing switches to SpreadCycle.
_DEFAULT_HOMING_SPEED = 20.0
_HOMING_TPWMTHRS_HEADROOM = 1.25


# @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
def _tpwmthrs(joint: Stepper, driver: Driver, stall: int) -> int:
    """TMC2209 ``TPWMTHRS`` register value (0 = StealthChop at all speeds).

    When ``stealthchop_threshold`` is set to a finite speed (< 999999 mm/s),
    switch to SpreadCycle above that speed. When sensorless homing (``stall``)
    forced StealthChop on while ``stealthchop_threshold`` is unset/0, switch to
    SpreadCycle above ``1.25 × homing_speed`` so StallGuard works during homing
    without leaving printing moves in StealthChop.
    """
    threshold = driver.stealthchop_threshold
    if threshold is not None and threshold >= _STEALTHCHOP_ALWAYS_THRESHOLD:
        return 0
    if threshold is not None and threshold > 0:
        vel_mm_s = float(threshold)
    elif stall > 0:
        vel_mm_s = max(float(joint.homing_speed or _DEFAULT_HOMING_SPEED), 10.0) * _HOMING_TPWMTHRS_HEADROOM
    else:
        return 0
    rot_dist = joint.rotation_distance
    if not rot_dist or rot_dist <= 0:
        return 0
    full_steps = joint.full_steps_per_rotation or 200
    gear_ratio = joint.gear_ratio or 1.0
    # TSTEP = f_clk * rotation_distance / (256 * full_steps * gear_ratio * velocity)
    value = round(_TMC2209_CLK_HZ * rot_dist / (256.0 * full_steps * gear_ratio * vel_mm_s))
    return max(1, min(value, 0xFFFFF))


class RemoraDriverFirmwareMapper:
    """One `TMC2209` firmware module per joint whose driver has a UART pin."""

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def to_fragment(joints: list[Stepper], drivers_by_id: Mapping[str, Driver]) -> HalFragment:
        fragment = HalFragment()
        for joint in joints:
            driver = drivers_by_id.get(joint.driver) if joint.driver else None
            if driver is None or driver.type != "TMC2209" or not driver.uart_pin:
                continue

            joint_id = joint.id
            parsed = PinStringMapper.from_string(driver.uart_pin)
            run_current_a = _DEFAULT_RUN_CURRENT_A if driver.run_current is None else driver.run_current

            # In Klipper `microsteps` is a key of [stepper_x], not of
            # [tmc2209 stepper_x]: the joint carries it, and the axis
            # SCALE is computed from the joint's value. The driver must
            # run exactly that resolution or the axis moves the wrong
            # distance (this used to read the driver record only and sent
            # 16 for every driver: a Z with 32 moved half the distance).
            microsteps = joint.microsteps or driver.microsteps or _DEFAULT_MICROSTEPS

            stall = driver.stall_sensitivity or _DEFAULT_STALL_SENSITIVITY
            stealth = bool(driver.stealthchop_threshold or stall)
            tpwmthrs = _tpwmthrs(joint, driver, stall) if stealth else 0
            module: dict[str, object] = {
                "Name": f"driver_{joint_id}",
                "Thread": "On load",
                "Type": "TMC2209",
                "Comment": f"{joint_id} TMC driver",
                "RX pin": RemoraFirmwarePinMapper.to_firmware_pin(parsed.pin_id),
                "RSense": driver.sense_resistor or _DEFAULT_RSENSE,
                "Current": round(run_current_a * _AMPS_TO_MILLIAMPS),
                "Microsteps": microsteps,
                # StallGuard (sensorless homing) works in StealthChop only:
                # the firmware sets SGTHRS when both are on.
                "Stealth chop": "on" if stealth else "off",
                "Stall sensitivity": stall,
            }
            if tpwmthrs > 0:
                module["TPWMTHRS"] = tpwmthrs
            fragment.firmware_modules.append(
                FirmwareModuleRequest(mcu_id=parsed.mcu_id, module=module)
            )
        return fragment


__all__ = ["RemoraDriverFirmwareMapper"]
