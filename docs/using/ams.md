# AMS (multi-colour on a Remora board)

An **AMS** here is a filament changer you build yourself: one feed motor per filament (up to
four), a filament sensor per slot, driven by a **Remora AMS node**, a spare printer board
running the Remora AMS firmware. The machine backend talks to the board over a serial line,
outside LinuxCNC's realtime loop; the board makes the step pulses itself.

The board has no configuration of its own: the motors and sensors are in `[ams]` /
`[ams_slot <n>]`, and the backend sends them every time it connects. A tool change is the same
as with an [ACE Pro](ace.md) (`T<n>` → `M640 P<n>`, park, cut, swap, purge) and uses the same
card. A machine has an `[ace]` or an `[ams]`, not both.

## The board

Any Remora board can run the AMS firmware (Remora-m8p, `Firmware/build.sh`,
`ams/AMS_PROTOCOL.md`). Ready builds:

| Board | Firmware | Link |
|---|---|---|
| **Creality V4.3.1** (Ender-3 V2 Neo / Ender-3 Neo, STM32F103RE or GD32F303RE) | `FirmwareBin/STM32F103/CREALITY_V431_AMS/firmware.bin` | its USB port (CH340): `/dev/ttyUSB0` |
| BTT Manta M8P V2.0 | `FirmwareBin/STM32H723/BTT_MANTA_M8P_V2_AMS/firmware.bin` | the console UART PE8 / PE7, a USB-serial adapter |

**Flashing the Creality V4.3.1:** copy `firmware.bin` to an SD card under a name the board has
never flashed before (`ams-001.bin`, then `ams-002.bin`, …), put it in, power on, wait 20 s.

The Creality V4.3.1's pins:

| | step | dir | enable |
|---|---|---|---|
| X driver | `PC2` | `PB9` | `!PC3` (shared by all four) |
| Y driver | `PB8` | `PB7` | `!PC3` |
| Z driver | `PB6` | `PB5` | `!PC3` |
| E driver | `PB4` | `PB3` | `!PC3` |

Slot sensors on the endstop plugs: X `PA5`, Y `PA6`, Z `PA7`, the probe plug `PB1`
(`^` pull-up; switches that close to ground when filament is there read `!^PA5`, or `^PA5` when
they open).

## Configuration

```ini
[input_pin toolhead_filament]      # on the printer's own Remora board, as for the ACE
pin: ^PG11

[ams]
toolhead_sensor: toolhead_filament
# hub_sensor: ams_hub              # an [input_pin], optional
serial: /dev/ttyUSB0               # default; better /dev/serial/by-id/...
# baud: 115200
enable_pin: !PC3                   # default enable pin of every slot (`!`: active low)
accel: 500                         # mm/s² of every feed move (0: no ramp)
bowden_length: 700                 # AMS -> toolhead sensor (mm)
approach_length: 80
feed_speed: 60
retract_speed: 60
approach_speed: 15
# ... and every other [ace] key: park_x / park_y, z_lift, cutter_*, cut_retract,
#     sensor_to_nozzle, load_speed, purge_length, purge_speed, unload_length, timeout

[ams_slot 0]
step_pin: PC2
dir_pin: PB9                       # `!` reverses the motor
sensor_pin: ^PA5                   # filament in this slot (optional)
rotation_distance: 22.6            # mm of filament per motor turn (drive gear circumference)
microsteps: 16
# full_steps_per_rotation: 200
# enable_pin: !PC3                 # if it differs from [ams]'s

[ams_slot 1]
step_pin: PB8
dir_pin: PB7
sensor_pin: ^PA6
rotation_distance: 22.6
microsteps: 16
```

Slots are numbered from 0 without gaps (`T0` … `T3`). Pins are the AMS board's: `PB4` or `PB_4`,
`!` inverts, `^` pull-up, `~` pull-down. The board makes up to 20000 steps/s per motor; a speed
that needs more is refused (fewer microsteps).

## How it runs

- On connect the backend sends the slots and polls the board several times a second. If the
  backend or the cable goes away for 1 s, the board stops and disables every motor.
- **Load:** feed `bowden_length - approach_length` fast, then slowly until the toolhead sensor
  triggers; then the slot's motor is **released**, so the extruder pulls the filament through
  it while printing. **Unload:** wind `unload_length` back, the sensors must be clear.
- A slot with a sensor that sees no filament is "empty" and cannot be loaded; a slot without a
  sensor counts as loaded (the toolhead sensor decides).
- The card shows "AMS", only the configured slots and no dryer; the console's `ACE_FEED` /
  `ACE_RETRACT` move a slot by hand, the drying commands are refused.
- Without the board (no HAL, or `LINUXCNC_UI_ACE_SIM=1`) the backend runs a simulated one.
