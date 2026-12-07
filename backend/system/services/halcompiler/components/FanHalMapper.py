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
from models.machineconfig.HalFragmentModels import (
    SERVO_THREAD,
    Addf,
    HalFragment,
    PinRequest,
    PinRole,
)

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
        delay, conv_on, conv_idle, total = (f"idle-{fan_id}", f"conv-{fan_id}", f"conv-{fan_id}-idle",
                                            f"sum-{fan_id}")
        return HalFragment(
            loadrt=[
                f"loadrt timedelay names={delay}",
                f"loadrt conv_bit_float names={conv_on}",
                f"loadrt conv_bit_float names={conv_idle}",
                f"loadrt sum2 names={total}",
            ],
            addf=[Addf(name, SERVO_THREAD, order=1) for name in (delay, conv_on, conv_idle, total)],
            setp=[
                f"setp {delay}.on-delay 0",
                f"setp {delay}.off-delay {_fmt(timeout)}",
                f"setp {total}.gain0 {_fmt((speed - idle) * _FAN_SPEED_TO_PERCENT)}",
                f"setp {total}.gain1 {_fmt(idle * _FAN_SPEED_TO_PERCENT)}",
            ],
            nets=[
                # the motors on: fan_speed; idle_timeout s after: idle_speed
                f"net {fan_id}-motors motion.motion-enabled => {delay}.in {conv_on}.in",
                f"net {fan_id}-idle <= {delay}.out",
                f"net {fan_id}-idle => {conv_idle}.in",
                f"net {fan_id}-on-frac <= {conv_on}.out",
                f"net {fan_id}-on-frac => {total}.in0",
                f"net {fan_id}-idle-frac <= {conv_idle}.out",
                f"net {fan_id}-idle-frac => {total}.in1",
                f"net {fan_id}-SP <= {total}.out",
            ],
            requests=[FanHalMapper._request(fan)],
        )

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
        compare, conv, scale = f"comp-{fan_id}", f"conv-{fan_id}", f"scale-{fan_id}"
        return HalFragment(
            loadrt=[
                f"loadrt comp names={compare}",
                f"loadrt conv_bit_float names={conv}",
                f"loadrt scale names={scale}",
            ],
            addf=[Addf(name, SERVO_THREAD, order=1) for name in (compare, conv, scale)],
            setp=[
                # out once in1 (the reading) > in0 + hyst/2, back off below in0 - hyst/2
                f"setp {compare}.in0 {_fmt(target)}",
                f"setp {compare}.hyst {_fmt(2 * delta)}",
                f"setp {scale}.gain {_fmt((high - low) * _FAN_SPEED_TO_PERCENT)}",
                f"setp {scale}.offset {_fmt(low * _FAN_SPEED_TO_PERCENT)}",
            ],
            nets=[
                f"net {TemperatureSensorHalMapper.sensor_signal(sensor)} => {compare}.in1",
                f"net {fan_id}-on <= {compare}.out",
                f"net {fan_id}-on => {conv}.in",
                f"net {fan_id}-on-frac <= {conv}.out",
                f"net {fan_id}-on-frac => {scale}.in",
                f"net {fan_id}-SP <= {scale}.out",
            ],
            requests=[FanHalMapper._request(fan)],
        )

    # -- kind: part ---------------------------------------------------- #

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def _part_fragment(fan: Fan) -> HalFragment:
        fan_id = fan.id
        return HalFragment(
            requests=[
                PinRequest(
                    signal=f"{fan_id}-SP",
                    role=PinRole.ANALOG_OUT,
                    pin=PinStringMapper.from_string(fan.pin),
                    owner=fan_id,
                )
            ]
        )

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
        wcomp = f"wcomp-{fan_id}"
        conv = f"conv-{fan_id}"
        scale = f"scale-{fan_id}"

        fragment = HalFragment(
            loadrt=[
                f"loadrt wcomp names={wcomp}",
                f"loadrt conv_bit_float names={conv}",
                f"loadrt scale names={scale}",
            ],
            addf=[
                Addf(wcomp, SERVO_THREAD, order=1),
                Addf(conv, SERVO_THREAD, order=1),
                Addf(scale, SERVO_THREAD, order=1),
            ],
            setp=[
                f"setp {wcomp}.min {heater_temp}",
                f"setp {wcomp}.max 999.0",
                f"setp {scale}.gain {fan_speed * _FAN_SPEED_TO_PERCENT}",
            ],
            nets=[
                # Reads the same `<sensor>-PV` signal the heater's own
                # PID/watermark loop already reads (HeaterHalMapper) —
                # HAL allows any number of readers on one signal, so
                # this is just another consumer, never a second writer.
                f"net {sensor_id}-PV => {wcomp}.in",
                f"net {fan_id}-on <= {wcomp}.out",
                f"net {fan_id}-on => {conv}.in",
                f"net {fan_id}-on-frac <= {conv}.out",
                f"net {fan_id}-on-frac => {scale}.in",
                f"net {fan_id}-SP <= {scale}.out",
            ],
            requests=[
                PinRequest(
                    signal=f"{fan_id}-SP",
                    role=PinRole.ANALOG_OUT,
                    pin=PinStringMapper.from_string(fan.pin),
                    owner=fan_id,
                )
            ],
        )
        return fragment


__all__ = ["FanHalMapper"]
