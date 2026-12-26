# Config reference

Every section and key the profile accepts, in the style of
[Klipper's Config Reference](https://www.klipper3d.org/Config_Reference.html): a key shown
`#commented` is optional and shows its default; a key without `#` is required. Sections that
mean the same as in Klipper use Klipper's names.

## Micro-controller

### [mcu]

The board (a Remora board on SPI, Ethernet, a CAN node, a VFD). One `[mcu]`; more as
`[mcu <name>]`, their pins prefixed `<name>:`.

```ini
[mcu]
#connection: remora-spi
#   How the host reaches the board: remora-spi, remora-eth, remora-can (a CAN node behind a
#   remora-spi hub), parallelport, vfd_rs485, io_board (a slow USB IO board, see
#   [io_board]), ethercat, usb_arduino, dummy.
#board:
#   The board's name (e.g. BIGTREETECH OCTOPUS). On remora-spi it also picks the
#   firmware family: an LPC1768 / LPC1769 board (SKR v1.1 - v1.4, MKS SBASE / SGEN L,
#   Smoothieboard, Re-ARM, Azteeg X5) loads remora_lpc and gets no SD-card config
#   sync; any other name (or none) is an STM32 board.
#interface:
#   The transport's device: the spidev path for remora-spi, socket:// for remora-eth, a
#   serial port for vfd_rs485 and io_board.
#baud_rate:
#   The serial line speed (vfd_rs485: 9600, io_board: leave it out, see [io_board]).
#board_reset_pin:
#   A pin on the Remora board that resets it (remora-spi / remora-eth).
```

**Host side of an SPI link** (`remora-spi` only; case-sensitive, as the driver spells them):

```ini
#SPI_freq:
#   SPI clock in Hz, e.g. 1000000 (BTT CB1, Pi 5).
#SPI_clk_div: 64
#   Instead of SPI_freq: the bcm2835 clock divider (Pi 3 / 4).
#PRU_base_freq: 40000
#   The board's base thread in Hz; 20000 on a Manta M8P v1 (STM32G0), 40000 on the
#   Manta M8P V2.0 (STM32H723) and an Octopus. Also the most steps
#   per second a motor gets: at 20000 and 80 steps/mm a motor turns at most 250 mm/s.
#step_rate:
#   The most steps per second per motor, above PRU_base_freq, 10000 to 100000. Only for
#   firmware that makes the steps on its step timer ("Step Generator": "Interrupt", the
#   default where the board has one, e.g. an STM32H7); the base thread stays at
#   PRU_base_freq. Unset: PRU_base_freq. On the STM32G0 (Manta M8P v1) leave it unset:
#   the M0+ has little time to spare for more steps.
#spi_cs_pin:
#spi_cs_chip:
#   Chip select on a host GPIO and its gpiochip (the CB1 has none on the header), e.g. PC10.
#reset_pin:
#reset_chip:
#   A host GPIO that resets the board, e.g. PC12.
#sync_config: True
#   Put config_<mcu>.txt on the board's SD card at every LinuxCNC start.
```

**CAN** — on the hub (`remora-spi`):

```ini
#can_bitrate: 1000000
#can_status_bit: 15
#   LinuxCNC input bit that is 1 only while every mandatory node runs (E-stop chain).
```

— and on a node (`connection: remora-can`):

```ini
[mcu toolhead]
connection: remora-can
canbus_uuid:
#   The node's UUID, 12 hex digits, printed by the hub's debug console.
#can_node:
#   1 … 15; default the next free one in declaration order.
#can_hub:
#   The hub's MCU name; default the machine's only remora-spi MCU.
#mandatory: True
#   Losing the node means E-stop.
```

### [io_board]

A slow IO board on USB (Remora node firmware): digital inputs, outputs and
move-based motors, through one userspace HAL component `io-<name>`. The same as
`[mcu <name>]` with `connection: io_board` (and `interface` for `serial`). Its pins
are prefixed `<name>:`, e.g. `pin: ams:PB4`; `!` inverts, `^` / `~` pull up / down.
No joints or PWM pins. When the link drops, every input reads low.

`io-<name>.connected` is TRUE only while the board reports that it runs the configuration and hears
the commands. `io-<name>.rx-errors` counts the frames that reached the board damaged: it must stand
still. `io-<name>.firmware` is the git commit of the board's firmware (hexadecimal).

```ini
[io_board ams]
serial:
#   The USB serial device, best /dev/serial/by-id/usb-...
#baud_rate: 250000
#   Leave it out. The speed is fixed in the board's firmware, 250000; another value here
#   only breaks the link.
#board:
#   The board's name, free-form.
```

### [estop]

Required, may be empty (an E-stop in the UI only).

```ini
[estop]
#fault_pin:
#   Input of a physical E-stop loop.
#out_pin:
#   Output that follows LinuxCNC's enable state.
```

## Kinematics

### [machine]

Klipper's `[printer]`.

```ini
[machine]
#kinematics: cartesian
#   cartesian or corexy.
#max_velocity:
#max_accel:
#   mm/s, mm/s² — the X / Y defaults when a stepper has none. A Remora motor's speed is
#   capped at 90 % of what its step rate allows (PRU_base_freq or step_rate / steps per
#   mm). On corexy the path speed is capped further, at the slowest X / Y motor's cap
#   / √2: a belt motor runs at X + Y, up to √2 times the head's speed on a diagonal.
#max_z_velocity:
#max_z_accel:
#minimum_cruise_ratio:
#square_corner_velocity:
#   Accepted for Klipper compatibility, no effect.
```

### [stepper]

One per motor: `[stepper_x]`, `[stepper_y]`, `[stepper_z]`; a second motor on an axis
`[stepper_y1]`, `[stepper_z1]`, … (it takes the first one's limits and homing keys unless it
has its own).

```ini
[stepper_x]
step_pin:
dir_pin:
#   ! reverses the axis.
#enable_pin:
microsteps:
rotation_distance:
#   mm per turn: per motor turn, or per output turn with gear_ratio.
#full_steps_per_rotation: 200
#   400 for a 0.9° motor.
#gear_ratio:
#   e.g. 50:17 (motor turns : output turns), chained 80:16, 3:1. Only with a gearbox.
#endstop_pin:
#   The home switch; probe:z_virtual_endstop homes Z on the probe,
#   tmc2209_stepper_x:virtual_endstop on the driver's stall output (sensorless homing).
#position_min: 0
position_max:
position_endstop:
#   Where the switch is.
#homing_speed: 10
#second_homing_speed:
#   The slow second touch; default homing_speed.
#homing_retract_dist: 5
#   After homing the axis moves this far off the switch.
#homing_positive_dir:
#   Home towards +; default from which end of travel position_endstop is at.
#deadband:
#pgain:
#   Remora position loop tuning of this joint.
```

Steps per mm: `microsteps × full_steps_per_rotation × gear_ratio / rotation_distance`.

### [tmc2209]

A TMC2209 driver on UART: `[tmc2209 stepper_x]`.

```ini
[tmc2209 stepper_x]
uart_pin:
run_current:
#hold_current:
#stealthchop_threshold:
#microsteps:
#interpolate:
#sense_resistor:
#diag_pin:
#   Sensorless homing: the board input the driver's DIAG is wired to (on a BTT board the
#   endstop input of that driver's DIAG jumper, e.g. ^PG6).
#driver_SGTHRS:
#   StallGuard threshold 0 … 255 (higher trips earlier). StallGuard needs StealthChop: the
#   driver runs it while this is set.
```

Sensorless homing — {doc}`../using/tuning`.

### [homing_override]

A homing routine: the Home buttons, `G28` and a program's start G-code run it.

```ini
[homing_override]
gcode:
#   G-code lines (indented). G28 X / Y / Z home those axes; it runs unhomed.
#   Z_TILT_ADJUST, BED_MESH_CALIBRATE [ADAPTIVE=1] and G29 (both) work too.
#axes: xyz
#   Axes whose home button runs it.
```

### [safe_z_home]

Z always homes at the same place: before Z homes (the routine's `G28 Z`, a bare `G28`, a
print's homing, MDI) X and Y are homed if they are not, then go to this position. Without
the section a Z that homes on the probe (`probe:z_virtual_endstop`) uses the bed centre with
the probe over it; a Z switch homes where it stands.

```ini
[safe_z_home]
home_xy_position: 117.5, 117.5
#   Nozzle position for homing Z (mm).
#speed: 50
#   X / Y travel speed (mm/s).
#z_hop: 0
#   Lift Z this far before the X / Y move (mm), at z_hop_speed (default 15 mm/s).
```

## Extruders and heaters

### [extruder]

A heater plus a motor — LinuxCNC's **A axis** (no E axis in LinuxCNC; uploads are converted).

```ini
[extruder]
step_pin:
dir_pin:
#enable_pin:
microsteps:
rotation_distance:
#full_steps_per_rotation: 200
#gear_ratio:
#nozzle_diameter:
#filament_diameter:
#min_extrude_temp: 170
#   No extruder move below this (the Remora "extruder" component stops it; homing is
#   ignored). 0 switches the guard off.
#pressure_advance: 0.0
#   mm of filament per mm/s of extrusion speed (SET_PRESSURE_ADVANCE, M900 at runtime).
#   Like Klipper, only while the head moves in X / Y — not on retracts, unretracts or
#   loading — and never faster than the extruder joint's MAX_VELOCITY.
#pressure_advance_smooth_time: 0.040
#   Seconds the advance is smoothed over.
#max_extrude_only_velocity:
#max_extrude_only_accel:
#   The extruder axis's limits (mm/s, mm/s^2). Default as Klipper: max_velocity /
#   max_accel x max_extrude_cross_section / the filament's area (with nozzle_diameter and
#   filament_diameter; else max_velocity / max_accel). Never above 90 % of what its step
#   generator can step: a CAN node 20 kHz, a remora-spi board its PRU_base_freq.
#max_extrude_cross_section:
#   mm^2, default 4 x nozzle_diameter^2 (only for the defaults above).
heater_pin:
sensor_type:
sensor_pin:
control:
#   pid or watermark.
#pid_Kp:
#pid_Ki:
#pid_Kd:
min_temp:
max_temp:
#   The highest target the heater accepts. Also the safety range: a reading
#   below min_temp (default 5, an open thermistor) or above max_temp (default
#   300 / 130 for a bed) turns the heater off and E-stops the machine.
#max_power: 1.0
#   Duty ceiling, 0.0 … 1.0.
```

#### Heater safety

Every heater with a sensor goes through the `heater` HAL component (Remora-m8p
`LinuxCNC/Components/Heater`; `scripts/install_hal_components.sh` installs it). It
runs in the servo thread, so it acts even when the UI or the host stalls:

* the heater heats only while the board answers and the machine is out of E-stop;
* **min / max temperature**: a reading outside `min_temp` … `max_temp` (or none) is a
  fault, also while the heater is off, from 2 s after the board link came up;
* **thermal runaway** (the heater's following error, Klipper's `verify_heater`): every
  second the temperature is more than 5 °C below the target adds the difference to a
  sum; at 120 °C·s it is a fault — a thermistor or heater fallen out of its block, a
  strong draught. Back within 5 °C clears the sum. While heating up the temperature
  must rise 2 °C every 20 s (a bed: 60 s), else the sum decides ("not heating at the
  expected rate": a broken heater, fuse or wire).

A fault turns the heater output off at once and, through the faults of all heaters
chained into the E-stop latch, puts the machine in E-stop; every heater target goes to
0 and the console names the heater and the reason. The E-stop cannot be reset while a
temperature is still out of range. On top of this the Remora firmware switches a
heater's PWM off by itself when its own reading leaves the range.

### [heater_bed]

```ini
[heater_bed]
heater_pin:
sensor_type:
sensor_pin:
control:
#pid_Kp:
#pid_Ki:
#pid_Kd:
min_temp:
max_temp:
#max_power: 1.0
```

### [heater_generic]

`[heater_generic chamber]` — the same keys as `[heater_bed]`.

### [temperature_sensor]

A temperature without a heater: `[temperature_sensor chamber]`.

```ini
[temperature_sensor chamber]
sensor_type:
#   A thermistor (Generic 3950, …), temperature_host (the host's CPU, no pin) or
#   temperature_mcu (the Remora board's MCU, no pin).
#sensor_pin:
#thermal_zone:
#   temperature_host: the /sys/class/thermal zone; CB1: 2 = CPU.
```

### [firmware_retraction]

What a slicer's `G10` / `G11` (*Use firmware retraction*) do; the upload turns them into these
moves on the extruder.

```ini
[firmware_retraction]
#retract_length: 0
#   mm; 0: G10 / G11 are not converted (commented out).
#retract_speed: 20
#unretract_extra_length: 0
#unretract_speed: 10
```

### [adaptive_purge]

What a file's `LINE_PURGE` (KAMP; `ADAPTIVE_PURGE` works too) becomes: a purge line just in front
of the print — `purge_margin` before its front edge (lowest Y), centred on it in X, inside the
X / Y travel. Every machine with an extruder has it, with these defaults (KAMP's names and values).
Files uploaded before a change keep their old line: upload again.

```ini
[adaptive_purge]
#purge_height: 0.8
#   Z of the line (mm).
#tip_distance: 0
#   mm of filament pushed first, before the line (the tip back to the nozzle).
#purge_margin: 10
#   mm between the line and the print.
#purge_amount: 30
#   mm of filament; the line is as long (shorter at the bed's edge, less filament).
#flow_rate: 12
#   mm³/s while purging (sets the speed).
```

Slicer start G-code, Klipper style:

```text
G28
BED_MESH_CALIBRATE ADAPTIVE=1
M109 S[nozzle_temperature_initial_layer]
LINE_PURGE
```

### [filament_change]

What `M600` does (not Klipper's: there M600 is a macro). Every machine with an extruder gets
M600, with these defaults.

```ini
[filament_change]
#park_x:
#park_y:
#   Machine coordinates; default the X / Y minimum.
#z_lift: 10
#unload_length: 50
#unload_speed: 10
#load_length: 50
#load_speed: 5
#purge_length: 20
#purge_speed: 2
#   mm, mm/s.
```

## Probes and levelling

### [probe]

```ini
[probe]
pin:
#x_offset: 0
#y_offset: 0
#   The probe relative to the nozzle, mm.
#z_offset:
#   The nozzle's height above the bed when the probe triggers — measure it with
#   PROBE_CALIBRATE. With Z homed on the probe it is Z at the trigger point.
#second_speed: 1
#   Every probe point is probed twice: fast (the command's speed) to find the bed,
#   then at this speed (mm/s) from second_retract above it. 0 probes once.
#second_retract: 1
#   How far above the first trigger the slow pass starts (mm); raised further,
#   0.5 mm at a time, while the probe still reports triggered.
```

On a Remora board that also drives Z, the probe gets a **probe latch**: the board captures
Z's step count at the trigger edge (40 kHz), and probing uses that instead of LinuxCNC's
1 ms sample — see {doc}`../using/probing-levelling`.

### [tool_length_sensor]

A tool setter, wired together with the probe into LinuxCNC's one probe input.

```ini
[tool_length_sensor]
pin:
```

### [z_tilt]

```ini
[z_tilt]
z_positions:
#   X, Y of each Z motor's pivot, one per line, in [stepper_z], [stepper_z1], … order.
points:
#   Nozzle X, Y of each probe point, one per line.
#speed: 50
#horizontal_move_z: 5
#probe_speed: 5
#retries: 0
#retry_tolerance: 0
#max_adjust: 5
```

### [bed_mesh]

```ini
[bed_mesh]
#probe_count: 3, 3
#mesh_min:
#mesh_max:
#   Where the probe touches; default the X / Y travel.
#speed: 50
#horizontal_move_z: 5
#probe_speed: 5
#zero_reference_position:
#   X, Y where the mesh is 0; default raw heights.
#adaptive_margin: 5
#   BED_MESH_CALIBRATE ADAPTIVE=1 probes the loaded print's area plus this (mm).
#adaptive: False
#   True: a print's own G29 probes adaptively too.
```

## Motion tuning

Input shaping, skew correction and the resonance test run in the Remora `jointshape`
component on the X / Y joints of a Remora machine. On a Cartesian machine it sits between
the joints and their step generators; on CoreXY before the belt mixing (A = X + Y,
B = X - Y), so it shapes the Cartesian X and Y as Klipper does. {doc}`../using/tuning`.

### [input_shaper]

```ini
[input_shaper]
#shaper_freq_x: 0
#shaper_freq_y: 0
#   Hz, 0 = off (SHAPER_CALIBRATE recommends them).
#shaper_type: mzv
#shaper_type_x:
#shaper_type_y:
#   zv, mzv, zvd or ei.
#damping_ratio_x: 0.1
#damping_ratio_y: 0.1
```

### [skew_correction]

```ini
[skew_correction]
#xy_skew_factor:
#   Or the calibration print's measurements (mm):
#xy_ac:
#xy_bd:
#xy_ad:
```

### [adxl345]

An ADXL345 accelerometer for `SHAPER_CALIBRATE`: the one on a CAN toolhead board (EBB42,
SB2209) — `cs_pin` on that node — or one on the host's SPI (BTT CB1, Raspberry Pi).

```ini
[adxl345]
#cs_pin:
#   On a CAN node: its chip select, e.g. sb2209:PB12. The node firmware reads the sensor and
#   the hub sends X / Y to LinuxCNC (two of the board's six process variables).
#spi_software_sclk_pin:
#spi_software_mosi_pin:
#spi_software_miso_pin:
#   On a node: other SPI pins than the EBB42 / SB2209 ones (PB10, PB11, PB2).
#spi_device: /dev/spidev1.1
#spi_speed: 5000000
#   On the host (no cs_pin): the spidev device and its clock.
#axes_map: x,y,z
#   Machine X, Y, Z as chip axes, e.g. -y,x,z.
#rate: 3200
#   Hz: 100 … 3200 on a node, 400 … 3200 on the host.
#accel_per_hz: 75
#   The test's acceleration (mm/s²) per Hz.
#min_freq: 5
#max_freq: 133
#hz_per_sec: 1
```

## Fans, LEDs and I/O

### [fan]

The part fan (`M106` / `M107`, the I/O card).

```ini
[fan]
pin:
#max_power: 1.0
#shutdown_speed: 0
```

### [heater_fan]

Runs while its heater is hot; not commandable. `[heater_fan hotend_fan]`.

```ini
[heater_fan hotend_fan]
pin:
#heater: extruder
#heater_temp: 50.0
#fan_speed: 1.0
#max_power: 1.0
#shutdown_speed: 0
```

### [controller_fan]

Runs while the motors are enabled (the stepper drivers' cooling), then
`idle_speed` for `idle_timeout` seconds after they were disabled, then off;
not commandable. LinuxCNC enables every motor at once (machine on), so
`stepper:` and `heater:` are accepted but not used.

```ini
[controller_fan driver_fan]
pin:
#fan_speed: 1.0
#idle_speed:
#   Default: fan_speed.
#idle_timeout: 30
#max_power: 1.0
#stepper:
#heater:
```

### [temperature_fan]

A fan switched by its own temperature sensor — the sensor is a
`[temperature_sensor <name>]` of its own (in the temperature plot): full
`max_speed` above `target_temp + max_delta`, `min_speed` below
`target_temp - max_delta`. `control: pid` runs as a watermark too.

```ini
[temperature_fan host_fan]
pin:
sensor_type:
#   temperature_host (with thermal_zone), temperature_mcu, a thermistor
#   (with sensor_pin) or hal.
#sensor_pin:
#thermal_zone:
#target_temp: 40.0
#control: watermark
#max_delta: 2.0
#min_speed: 0.3
#max_speed: 1.0
#max_power: 1.0
```

### [neopixel]

```ini
[neopixel leds]
pin:
#chain_count: 1
#color_order: GRB
#initial_RED: 0.0
#initial_GREEN: 0.0
#initial_BLUE: 0.0
#initial_WHITE: 0.0
#segments:
#   LED groups with one colour each, e.g. 1, 2-3; default the whole chain.
```

### [output_pin]

A switched or PWM output, shown on the I/O card: `[output_pin case_light]`.

```ini
[output_pin case_light]
pin:
#pwm: False
#value: 0
#scale: 1
#   The UI's full value (PWM).
#cycle_time: 0.100
#shutdown_value: 0
```

### [input_pin]

An input shown on the I/O card that can run G-code or set outputs on its edges.

```ini
[input_pin door]
pin:
#rising_ngc:
#falling_ngc:
#   G-code lines (indented) run on the edge.
#rising_halpin_set:
#falling_halpin_set:
#   <output_pin>, <value> lines — in HAL, also while a program runs.
```

### [io_stepper]

A motor on an `[io_board]` that macros move, also while another motor of the board runs (an AMS
slot). It has no purpose of its own: it is no joint and no AMS slot. The calls are in
{doc}`../using/macros`. A board has at most 8 motors, the AMS slots included.

```ini
[io_stepper rewind]
#   The name: a small letter, then small letters, digits and _ (at most 16).
step_pin:
dir_pin:
#enable_pin:
#   All on the same [io_board], e.g. ams:PB6; ! inverts. Motors may share the enable pin (the
#   Creality boards have one for all drivers: they are energised together). List it in
#   [duplicate_pin_override] then, and write it the same way, with or without !, everywhere.
rotation_distance:
#   Travel per motor turn. Its unit is the unit of every length, speed and accel of this
#   motor: mm, or 360 for degrees.
#microsteps: 16
#full_steps_per_rotation: 200
#accel: 500
#   0: no ramp.
#stop_sensor:
#   The name of an [input_pin], on any board, that can end a move. Without it a move ends
#   only at its distance.
```

The position is unknown after a power cycle; something like a door needs a switch at one end
at least.

### [duplicate_pin_override]

```ini
[duplicate_pin_override]
pins:
#   Pins that may be used by more than one section.
```
