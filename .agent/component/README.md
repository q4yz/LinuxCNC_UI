# Component Templates — Compiler Contract

Each file in this folder defines ONE component that may appear in a
machine `.cfg`, in three (MCUs: four) fixed sections:

1. **INGESTION** — the hand-written `.cfg` block and its parameters.
2. **UI ABSTRACTION** — the `hardware.json` fragment it produces.
3. **COMPILATION** — the `machine.ini` / `machine.hal` /
   `webgui_connections.hal` it emits.
4. **PIN ROUTER** *(MCU templates only)* — how generic pin exports
   from other components get bound to this MCU's physical hardware.

This file holds what all of them share: the pin grammar, the MCU
capability classes, and the validation rules a compiler must enforce.

## Index

| File | Component | Notes |
|---|---|---|
| `template.md` | — | Blank skeleton for a new component. |
| `stepper.md` | `[stepper_<axis>]` | Axis / joint. Class A shown. |
| `exturder.md` | `[extruder]` | Heater + joint. (Filename is transposed.) |
| `heater.md` | `[heater_*]` | Bed / hot end (its own sensor inline). |
| `temperature_sensor.md` | `[temperature_sensor NAME]` | Optional, many. A reading with no heater: board thermistor or any float HAL pin/signal (host CPU); shown in the temperature plot. |
| `fan.md` | `[fan]`/`[fan_generic *]`, `[heater_fan *]` | Part (commandable) vs. heater-gated (HAL-managed only). |
| `analog_spindle.md` | `[spindle_analog]` | 0–10 V via `pwmgen`. Class A only. |
| `digital_spindle.md` | `[spindle]` | Any transport — declares pins, routed by its MCU. |
| `estop.md` | `[estop]` | Required exactly once. UI pulse chain unconditional; physical chain optional. |
| `probe.md` | `[probe]`, `[tool_length_sensor]` | Both optional. Both trigger `motion.probe-input`; when both are declared they are OR-ed (`or2`). |
| `bed_mesh.md` | `[bed_mesh]` | Optional. `probe_count` only; Z compensation via the Remora `compensation` component, summed with the pause lift into `axis.z.eoffset-counts`. |
| `io_pins.md` | `[output_pin NAME]`, `[input_pin NAME]` | Optional, many. Switched / PWM outputs and inputs (edge G-code via halui MDI); UI card with fan sliders. |
| `homing_override.md` | `[homing_override]` | Optional, one. The homing routine: `G28 <axes>` homes, other lines run as MDI (e.g. lift Z, home X/Y, home Z at the bed centre). |
| `z_tilt.md` | `[z_tilt]` | Optional, one. Levels a multi-motor Z axis: probe points, plane fit, a HAL offset per Z motor; `Z_TILT_ADJUST` in macros / the homing routine. |
| `gcode_upload.md` | (uploads), `macros/start.ngc` | Slicer `.gcode` converted to `.ngc` on upload (E -> A, Marlin codes, macro calls); Marlin M104/M109/M140/M190/M106/M107 as user M-code programs in machine_config/m_codes (M100-M199 cannot be remapped). |
| `neopixel.md` | `[neopixel NAME]` | Optional, many. WS2812 / SK6812 chains on a Remora board or CAN node (firmware `RGB` module); `SET_LED`, `M150`, dashboard colour pickers. |
| `corexy.md` | `[machine] kinematics: corexy` | CoreXY math in HAL (`sum2`, A = X + Y, B = X − Y) between the trivkins joints and Remora; not `corexykins`. |
| `mcu_parallelport.md` | `[mcu]` `type: parallelport` | **Class A.** |
| `mcu_spi_remora.md` | `[mcu]` `type: remora-spi` | **Class B.** |
| `mcu_can_remora.md` | `[mcu NAME]` `connection: remora-can` | **Class C** — a CAN node behind a remora-spi hub: digital I/O, Status Bit into the E-stop. |
| `mcu_ethercat.md` | `[mcu]` `type: ethercat` | **Class B.** |
| `mcu_vfd_rs485.md` | `[mcu]` `type: vfd_rs485` | **Class C** — carries a spindle, never a joint. |
| `failure_detector.md` | UI setting `smart.spaghetti_detector` | Not a config section: how to exchange or add the detector of the spaghetti detection. |
| `io_board.md` | `[io_board NAME]` / `[mcu NAME]` `connection: io_board` | **Class C** — a slow USB IO node (Remora node protocol): digital I/O and move-based motors through one userspace HAL component. |
| `mcu_usb_arduino.md` | `[mcu]` `type: usb_arduino` | **Class C — I/O only.** |
| `duplicate_pin_override.md` | `[duplicate_pin_override]` | Global directive, not a component — emits no HAL. |

Reference machines used to ground these: `machine_config/example/ender3/`
(Remora printer: heaters, extruder, PID) and
`machine_config/example/PrintNC-WEBGUI/` (parport router, stepgen,
estop chain).

---

## 1. Pin string grammar

Pin values are Klipper-style strings, since that is the source format
(`hardware.json.source = "KlipperToLinuxCNCCompiler"`):

```
[modifiers][<mcu_id>:]<pin_id>
```

| Part | Meaning |
|---|---|
| `!` | Invert the logic level. |
| `^` | Enable pull-up (input pins only). |
| `~` | Enable pull-down (input pins only). |
| `<mcu_id>:` | Which MCU block owns the pin. **Optional** — omitted means the MCU with `id: "mcu"`. |
| `<pin_id>` | The MCU-local pin name. Its shape is defined by the target MCU (`02` for parport, `PF13` for an STM32 running Remora, `din-0` for an EtherCAT slave). |

Examples: `!par0:02` → invert, mcu `par0`, pin `02`.
`^PC0` → pull-up, default mcu, pin `PC0`. `PE3` → default mcu, pin `PE3`.

**Parse order:** strip modifiers first (they may combine, e.g. `^!PC0`),
then split on the *first* `:`.

Modifiers are flags on the parsed pin, not part of `pin_id`:

```json
{ "raw": "^!PC0", "mcu_id": "mcu", "pin_id": "PC0", "invert": true, "pullup": true, "pulldown": false }
```

---

## 2. MCU capability classes

The MCU decides **how motion reaches the motor**, which in turn decides
what the stepper component is allowed to emit. This is the single most
important branch in the compiler.

| Class | Motion interface | MCUs | Consequences |
|---|---|---|---|
| **A — step/dir realtime** | LinuxCNC software `stepgen` makes pulses; the MCU is a dumb pin driver. | `parallelport` | Needs a `base-thread` (`BASE_PERIOD`). Stepper exports `<joint>-step` / `-dir` / `-enable` for the router to bind. |
| **B — position command** | The MCU/drive runs its own motion engine; LinuxCNC sends a position (or velocity) setpoint per servo cycle. | `remora-spi`, `ethercat` | **No `stepgen`, no `base-thread`.** `joint.N.motor-pos-cmd` is wired straight to the MCU's position pin. Physical step/dir pins live in the MCU's *own* config (Remora `config.txt`, EtherCAT slave XML) — they never appear as HAL nets. |
| **C — I/O only** | None. | `usb_arduino`, `vfd_rs485`, `io_board` | Must **reject** any joint/stepper pin. Only endstops, buttons, relays, lamps, spindles, non-critical sensors. Userspace latency: `servo-thread` only, never `base-thread`. |

**Every controller is an MCU — including a VFD.** A spindle drive sits
on its own bus and owns addressable signals, so it is modelled the same
way a parallel port or a Remora board is, and components reach it by
naming its pins (`run_pin: vfd0:run-forward`). That is what keeps
`digital_spindle.md` a single template: the transport lives in the MCU,
never in the component. A component that names a protocol instead of a
pin cannot be routed, and is the one shape to avoid when adding to this
folder.

A joint's `step_pin` / `dir_pin` therefore mean two different things
depending on the class it resolves to:

* Class A → a HAL net endpoint the router emits (`parport.0.pin-02-out`).
* Class B → a value copied into the MCU's firmware/slave config; the
  HAL side only ever sees `remora.joint.0.pos-cmd` / the CiA402 PDO.

---

## 3. Validation rules

A machine is valid only if all of these hold. Each rule names the error
a compiler should raise. These are the **global** rules; each component
template's § 4 adds its own local ones (`E_HEATER_ID_PREFIX`,
`E_EXTRUDER_NO_AXIS`, `E_MOTION_ON_IO_MCU`, …).

**Referential**

* `E_UNKNOWN_MCU` — every parsed `mcu_id` matches an `mcus[].id`.
* `E_NO_DEFAULT_MCU` — a pin omits `<mcu_id>:` but no MCU has `id: "mcu"`.
* `E_UNKNOWN_REF` — every `axes[].endstop`, `joints[].driver`,
  `tools[].sensor` and `tools[].fan` resolves to a declared id.
* `E_PIN_CONFLICT` — the same `(mcu_id, pin_id)` is claimed twice.
  Two axes referencing the *same* `endstops[]` entity never trigger
  this (they were always one claim, not two — see `stepper.md` § 3);
  an operator can additionally allowlist a specific pin via
  `[duplicate_pin_override]` (`duplicate_pin_override.md`) for the
  rarer case of two genuinely independent entities sharing one pin on
  purpose.
* `E_SHARED_ENABLE_POLARITY` — motors of an IO board share an enable pin,
  one with `!` and one without (`io_board.md` § 3).

**Motion**

* `E_MOTION_ON_IO_MCU` — a joint pin resolves to a class C MCU.
* `E_MIXED_MOTION_CLASS` — joints resolve to MCUs of different classes.
  (One machine, one motion interface — mixing a parport stepgen joint
  with a Remora position joint is not supported.)
* `E_NO_BASE_THREAD` — a class A machine has no MCU that defines
  `BASE_PERIOD`.
* `E_JOINT_NUMBERING` — `joints[].joint_number` is not `0..n-1`
  contiguous; `[KINS] JOINTS` must equal the joint count.
* `E_AXIS_WITHOUT_JOINT` — an axis lists no `joint_numbers`.

**Ranges**

* `E_LIMITS` — `position_min < position_max`, and
  `position_min <= position_endstop <= position_max`.
* `E_RPM_RANGE` — `min_rpm < max_rpm` on every spindle.
* `E_TEMP_RANGE` — `min_temp < max_temp` on every heater.

**Spindle**

* `E_MULTIPLE_SPINDLES` — more than one tool drives `spindle.0`.
  Additional spindles need explicit `spindle.N` assignment and
  `[TRAJ] SPINDLES = N`.

---

## 4. Emission order (`machine.hal`)

HAL is order-sensitive: a `net` may not reference a pin whose component
has not been loaded, and `addf` order defines execution order within a
thread. Emit in this order:

1. `loadrt` kinematics + `motmod` (from `[KINS]` / `[EMCMOT]`).
2. `loadrt` the MCU driver(s) — class A also `loadrt stepgen`.
3. `loadusr -W` userspace components (`vfdmod`, `lcec_conf`, Arduino bridge).
   `-W` matters: it blocks until the component's pins exist.
4. `addf` — base-thread first (read → make-pulses → write → reset),
   then servo-thread (read → motion → write).
5. `setp` configuration.
6. `net` — one line per signal: `net <signal> <writer> => <readers>`.

`addf` order tiers in the servo thread (`Addf.order`): 0 = read inputs,
1 = motion controller, 2 = processing, 3 = write outputs. The OR gates of
the probe and the E-stop faults use 0.5: after the inputs, before motion.

**Signals.** A mapper never writes a `net` line. It asks for a signal by
name and connects pins (`services/halcompiler/netlist.py`):

```python
get_signal("bed-mesh-x").write("axis.x.pos-cmd").read("bed-mesh.x")
```

`get_signal` always works: it returns the signal, or creates it on first
use. A signal has one writer; a second one is a compile error. The
signals that several components may write are one list,
`services/halcompiler/signals.py`. **To add one, add a line there:**

```python
AMS_PAUSE = SignalDef("ams-pause", Logic.OR, gate="ams-pause-or", order=3)
```

`AMS_PAUSE.write(pin)` and `get_signal("ams-pause").write(pin)` are the
same. The result follows the writers the machine has: none = nothing in
the file, one = a direct net, several = the gate chain (`<gate>`,
`<gate>-2`, …). Incomplete signals are not reported (a machine without an
E-stop pin is fine). A normal signal with readers only is still written:
its writer is often in `webgui_connections.hal`.

A component mapper never needs to worry about *another* mapper wanting
the same realtime component (`scale`, `conv_bit_float`, `PIDcontroller`,
`wcomp`, `comp`, `near`, `not`, ...) — two heaters both wanting a PID
loop, or a heater-gated fan and a watermark heater both wanting
`conv_bit_float`, is ordinary. Emit your own `loadrt <comp>
names=<your-name>` line per instance as usual; `render_hal` merges every
`names=`-style `loadrt` line for the same component into one
`loadrt <comp> names=a,b,c` at render time, since LinuxCNC's realtime
loader can only load a given component module once per session — two
separate `loadrt <comp>` calls fail the second one at boot ("already
exists"), and no mapper can see what component names another mapper
already used. This is why the real reference HAL
(`machine_config/example/ender3/3Dprinter.hal`) loads its two heaters'
PID controllers as one `loadrt PIDcontroller names=PID-bed,PID-ext0`,
never two lines.

---

## 5. Conventions for signal names

Components must not invent per-MCU names; they export
hardware-agnostic signals that the router consumes:

| Signal | Direction | Exported by |
|---|---|---|
| `<joint_id>-step` | out of stepgen | stepper (class A only) |
| `<joint_id>-dir` | out of stepgen | stepper (class A only) |
| `<joint_id>-enable` | out of `joint.N.amp-enable-out` | stepper |
| `<axis_id>-home-sw` | into `joint.N.home-sw-in` | stepper |
| `spindle-forward` / `spindle-reverse` | out of `spindle.0.*` | spindle |
| `spindle-speed-cmd` | out of `spindle.0.speed-out` | spindle |
| `spindle-at-speed` | into `spindle.0.at-speed` | spindle |
| `estop-out` | out of `iocontrol.0.user-enable-out` | estop (`EstopHalMapper`, class A/C only — see `estop.md` § 3) |
| `estop-fault` | into `estop-latch.0.fault-in` | estop (`EstopHalMapper`, class A/C only) |
| `probe-in` | into `motion.probe-input` (or `probe-or.in0`) | probe (`ProbeHalMapper`, every class — see `probe.md` § 3) |
| `tool-length-sensor-in` | into `motion.probe-input` (or `probe-or.in1`) | tool-length sensor (`ProbeHalMapper`, see `probe.md` § 3) |
| `probe-or-out` | `probe-or.out` → `motion.probe-input` | only when both `[probe]` and `[tool_length_sensor]` have a pin |

`webgui.*` pins are the userspace UI component's surface — the
authoritative list is generated per machine into the `machine.hal`
template by `backend/system/services/machinetemplates/PinCatalog.py`.
Wire them in `webgui_connections.hal` only, never in `machine.hal`.
