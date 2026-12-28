"""One fan entry (`fans[]`) -> :class:`HalFragment` (`.agent/component/fan.md`).

Two fan `kind`s, matching Klipper's own two section types — mutually
exclusive control models, never both on the same fan:

* **`"part"`** (`[fan]` / `[fan_generic ...]`, plus a heater's own
  auto-derived placeholder sharing its `heater_pin`). Operator/G-code
  commandable. Gets its own direct pin route unconditionally — the
  writer side (`webgui.<id>` -> `<id>-SP`) lives in
  `webgui_connections.hal` via `FanWebguiMapper`, this mapper only
  ever emits the `PinRequest` so the router can bind the physical pin.

* **`"heater"`** (`[heater_fan <name>]`). Never operator/G-code
  commandable — the HAL wires it straight off the referenced heater's
  own sensor reading: a `wcomp` (window comparator) turns "block
  temperature > heater_temp" into a bit, `conv_bit_float` + `scale`
  turn that bit into 0 or `fan_speed` (as a percent, matching every
  other `remora.SP.N` channel's own 0-100 convention — heater.md's PID
  `CVmax`/watermark's `scale.gain` both default to 100.0 the same
  way). No `webgui_connections.hal` entry at all: nothing should be
  able to command it by hand. An honest gap, not a crash, when the
  referenced heater has no sensor to gate on — there is nothing to
  read a temperature from.

* **`"controller"`** (`[controller_fan <name>]`). Runs while the motors
  are enabled (`motion.motion-enabled`: LinuxCNC enables every joint at
  once), then `idle_speed` for `idle_timeout` s (a `timedelay`'s
  off-delay), then off: `sum2` of the two bits, `fan_speed - idle_speed`
  and `idle_speed` as its gains (percent).

* **`"temperature"`** (`[temperature_fan <name>]`, `control: watermark`).
  A `comp` with hysteresis on the fan's own sensor: on above
  `target_temp + max_delta` (`max_speed`), off below `target_temp -
  max_delta` (`min_speed`) — `scale` with `min_speed` as its offset.
"""

from __future__ import annotations

from typing import Mapping

from mappers.machineconfig import PinStringMapper
from models.machineconfig.HardwareJsonModels import Fan, TemperatureSensor, Tool
from .TemperatureSensorHalMapper import TemperatureSensorHalMapper
from models.machineconfig.HalFragmentModels import HalFragment, PinRequest, PinRole
from ..netlist import get_signal

#: Klipper's own default for a `[heater_fan]`'s trigger temperature.
_DEFAULT_HEATER_TEMP = 50.0
#: Klipper's own default fan_speed (0.0-1.0) once triggered.
_DEFAULT_FAN_SPEED = 1.0
#: `remora.SP.N` channels are 0-100 (percent) by this compiler's own
#: convention — matches heater.md's PID `CVmax`/watermark `scale.gain`
#: defaults (both 100.0) — not Klipper's own 0.0-1.0 `fan_speed` units.
_FAN_SPEED_TO_PERCENT = 100.0
#: Klipper's own [controller_fan] / [temperature_fan] defaults.
_DEFAULT_IDLE_TIMEOUT = 30.0
_DEFAULT_TARGET_TEMP = 40.0
_DEFAULT_MAX_DELTA = 2.0
_DEFAULT_MIN_SPEED = 0.3


# @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
def _fmt(value: float) -> str:
    return f"{round(float(value), 4):g}"


class FanHalMapper:
    """The `fans[]` component — direct pin route (`part`) or a
    temperature-gated one (`heater`)."""

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def to_fragment(
        fan: Fan,
        heaters_by_id: Mapping[str, Tool],
        sensors_by_id: Mapping[str, TemperatureSensor],
    ) -> HalFragment:
        if not fan.pin:
            return HalFragment()
        if fan.kind == "heater":
            return FanHalMapper._heater_fragment(fan, heaters_by_id, sensors_by_id)
        if fan.kind == "controller":
            return FanHalMapper._controller_fragment(fan)
        if fan.kind == "temperature":
            return FanHalMapper._temperature_fragment(fan, sensors_by_id)
        return FanHalMapper._part_fragment(fan)

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def _request(fan: Fan) -> PinRequest:
        return PinRequest(
            signal=f"{fan.id}-SP",
            role=PinRole.ANALOG_OUT,
            pin=PinStringMapper.from_string(fan.pin),
            owner=fan.id,
        )

    # -- kind: controller ------------------------------------------------ #

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def _controller_fragment(fan: Fan) -> HalFragment:
        fan_id = fan.id
        speed = _DEFAULT_FAN_SPEED if fan.fan_speed is None else fan.fan_speed
        idle = speed if fan.idle_speed is None else fan.idle_speed
        timeout = _DEFAULT_IDLE_TIMEOUT if fan.idle_timeout is None else fan.idle_timeout
        fragment = HalFragment(requests=[FanHalMapper._request(fan)])
        delay = fragment.load("timedelay", f"idle-{fan_id}", order=1, on_delay=0, off_delay=_fmt(timeout))
        conv_on = fragment.load("conv_bit_float", f"conv-{fan_id}", order=1)
        conv_idle = fragment.load("conv_bit_float", f"conv-{fan_id}-idle", order=1)
        total = fragment.load("sum2", f"sum-{fan_id}", order=1, gain0=_fmt((speed - idle) * _FAN_SPEED_TO_PERCENT),
                              gain1=_fmt(idle * _FAN_SPEED_TO_PERCENT))
        # the motors on: fan_speed; idle_timeout s after: idle_speed
        get_signal(f"{fan_id}-motors").write("motion.motion-enabled").read(f"{delay}.in", f"{conv_on}.in")
        get_signal(f"{fan_id}-idle").write(f"{delay}.out").read(f"{conv_idle}.in")
        get_signal(f"{fan_id}-on-frac").write(f"{conv_on}.out").read(f"{total}.in0")
        get_signal(f"{fan_id}-idle-frac").write(f"{conv_idle}.out").read(f"{total}.in1")
        get_signal(f"{fan_id}-SP").write(f"{total}.out")
        return fragment

    # -- kind: temperature ----------------------------------------------- #

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def _temperature_fragment(fan: Fan, sensors_by_id: Mapping[str, TemperatureSensor]) -> HalFragment:
        fan_id = fan.id
        sensor = sensors_by_id.get(fan.sensor or "")
        if sensor is None:
            return HalFragment()  # E_UNKNOWN_REF is the validator's
        target = _DEFAULT_TARGET_TEMP if fan.target_temp is None else fan.target_temp
        delta = _DEFAULT_MAX_DELTA if fan.max_delta is None else fan.max_delta
        low = _DEFAULT_MIN_SPEED if fan.min_speed is None else fan.min_speed
        high = _DEFAULT_FAN_SPEED if fan.max_speed is None else fan.max_speed
        fragment = HalFragment(requests=[FanHalMapper._request(fan)])
        # out once in1 (the reading) > in0 + hyst/2, back off below in0 - hyst/2
        compare = fragment.load("comp", f"comp-{fan_id}", order=1, in0=_fmt(target), hyst=_fmt(2 * delta))
        FanHalMapper._on_off(fragment, fan_id, f"{compare}.out", gain=_fmt((high - low) * _FAN_SPEED_TO_PERCENT),
                             offset=_fmt(low * _FAN_SPEED_TO_PERCENT))
        get_signal(TemperatureSensorHalMapper.sensor_signal(sensor)).read(f"{compare}.in1")
        return fragment

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def _on_off(fragment: HalFragment, fan_id: str, switch: str, **scale_pins: float | str) -> None:
        """The bit pin ``switch`` turns the fan on: bit -> float -> percent."""
        conv = fragment.load("conv_bit_float", f"conv-{fan_id}", order=1)
        scale = fragment.load("scale", f"scale-{fan_id}", order=1, **scale_pins)
        get_signal(f"{fan_id}-on").write(switch).read(f"{conv}.in")
        get_signal(f"{fan_id}-on-frac").write(f"{conv}.out").read(f"{scale}.in")
        get_signal(f"{fan_id}-SP").write(f"{scale}.out")

    # -- kind: part ---------------------------------------------------- #

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def _part_fragment(fan: Fan) -> HalFragment:
        return HalFragment(requests=[FanHalMapper._request(fan)])

    # -- kind: heater ---------------------------------------------------- #

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def _heater_fragment(
        fan: Fan,
        heaters_by_id: Mapping[str, Tool],
        sensors_by_id: Mapping[str, TemperatureSensor],
    ) -> HalFragment:
        fan_id = fan.id
        heater = heaters_by_id.get(fan.heater or "")
        sensor_id = heater.sensor if heater else None
        if not sensor_id or sensor_id not in sensors_by_id:
            # Honest gap: nothing to gate the fan on. The referenced
            # heater declares no sensor (or the reference itself is
            # unresolved — E_UNKNOWN_HEATER is the validator's job,
            # not this mapper's, which trusts a validated payload).
            return HalFragment()

        heater_temp = _DEFAULT_HEATER_TEMP if fan.heater_temp is None else fan.heater_temp
        fan_speed = _DEFAULT_FAN_SPEED if fan.fan_speed is None else fan.fan_speed
        fragment = HalFragment(requests=[FanHalMapper._request(fan)])
        wcomp = fragment.load("wcomp", f"wcomp-{fan_id}", order=1, min=heater_temp, max=999.0)
        FanHalMapper._on_off(fragment, fan_id, f"{wcomp}.out", gain=fan_speed * _FAN_SPEED_TO_PERCENT)
        # Reads the same `<sensor>-PV` signal the heater's own
        # PID/watermark loop already reads (HeaterHalMapper) —
        # HAL allows any number of readers on one signal, so
        # this is just another consumer, never a second writer.
        get_signal(f"{sensor_id}-PV").read(f"{wcomp}.in")
        return fragment


__all__ = ["FanHalMapper"]
