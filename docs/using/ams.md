# AMS (multi-colour on a Remora board)

An **AMS** here is a filament changer you build yourself: one feed motor per filament (up to
four), a filament sensor per slot, driven by a **Remora IO board**, a spare printer board
running the Remora IO board firmware. The machine backend talks to the board over a serial line,
outside LinuxCNC's realtime loop; the board makes the step pulses itself.

The board has no configuration of its own: the motors and sensors are in `[ams]` /
`[ams_slot <n>]`, and the backend sends them every time it connects. A tool change is the same
(`T<n>` → `M640 P<n>`, park, cut, swap, purge) and uses the same filament card.
card. A machine has an `[ace]` or an `[ams]`, not both.

## The board

The AMS hangs on a serial IO board (`[io_board]`) with the Remora node firmware (Remora-m8p,
`Firmware/build.sh`). Ready builds:

| Board | Firmware | Link |
|---|---|---|
| **Creality V4.3.1** (Ender-3 V2 Neo / Ender-3 Neo, STM32F103RE or GD32F303RE) | `FirmwareBin/STM32F103/CREALITY_V431_IO_BOARD/firmware.bin` | its USB port (CH340): `/dev/ttyUSB0` |
| BTT Manta M8P V2.0 | `FirmwareBin/STM32H723/BTT_MANTA_M8P_V2_IO_BOARD/firmware.bin` | PE8 (TX) / PE7 (RX), a 3.3 V USB-serial adapter |
| BTT Manta M8P V1.0 / V1.1 | `FirmwareBin/STM32G0B1/BTT_MANTA_M8P_IO_BOARD/firmware.bin` | PE8 (TX) / PE9 (RX), a 3.3 V USB-serial adapter |
| BTT Octopus / Octopus Pro, STM32F446 | `FirmwareBin/STM32F446/BTT_OCTOPUS_446_IO_BOARD/firmware.bin` | TFT header PA9 (TX) / PA10 (RX), a 3.3 V USB-serial adapter |
| BTT Octopus / Octopus Pro, STM32F429 | `FirmwareBin/STM32F429/BTT_OCTOPUS_429_IO_BOARD/firmware.bin` | TFT header PA9 (TX) / PA10 (RX), a 3.3 V USB-serial adapter |

The Manta V1 and Octopus builds have not been run on a board yet.

**Flashing the Creality V4.3.1:** copy `firmware.bin` to an SD card under a name the board has
never flashed before (`io-001.bin`, then `io-002.bin`, …), put it in, power on, wait 20 s.

Board firmware and the `io-board` HAL component belong together: update both. Firmware from before
2026-12-22 talks at another speed and does not connect any more.

**Firmware from before 2027-01-02 cannot wind back:** after a feed that ran its full length, the motor
does not start in the other direction (*the motor did not start*, error code 4, 0 mm moved). Flash the
current file. Until then, press and release E-stop before the move back.

### The card says "IO board not connected"

LinuxCNC gets no usable answer from the board. In a terminal, with LinuxCNC running:

- `halcmd show pin io-ams.connected` is the link itself, `halcmd show pin io-ams.rx-errors` the frames
  that reached the board damaged since its reset. If that number keeps rising, bytes get lost
  on the way (cable, or old firmware).
- `halcmd show pin io-ams.firmware` is the board's firmware commit; 0 means it does not say (older
  firmware).
- LinuxCNC's own output has lines that start with `io-ams:`. They say why: the port cannot be
  opened, a pin was refused, the board hears no commands, another protocol version.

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

[io_board ams]                     # the board; its pins are ams:PC2, ams:PB9, ...
serial: /dev/serial/by-id/usb-...  # ls /dev/serial/by-id

[ams]
toolhead_sensor: toolhead_filament
# hub_sensor: ams_hub              # an [input_pin], optional
enable_pin: !ams:PC3               # default enable pin of every slot (`!`: active low)
accel: 500                         # mm/s² of every feed move (0: no ramp)
bowden_length: 700                 # AMS -> toolhead sensor (mm)
approach_length: 80
feed_speed: 60
retract_speed: 60
approach_speed: 15
# ... and every other [ace] key: park_x / park_y, z_lift, cutter_*, cut_retract,
#     sensor_to_nozzle, load_speed, purge_length, purge_speed, unload_length, timeout

# enable_output: PB7               # optional: a printer board pin that is on while out of E-stop (see E-stop)

# buffer (optional): the name of an [analog_input] or [input_pin] section
# buffer: ams_buffer
# buffer_neutral: 0.5              # analog reading at rest (0 ... 1)
# buffer_tension: 0.9              # analog reading fully pulled (below neutral: reversed sensor)
# buffer_limit: 50                 # mm pulled at full tension without relief -> jam / runout (0: off)

[ams_slot 0]
step_pin: ams:PC2
dir_pin: ams:PB9                   # `!` reverses the motor
sensor_pin: ^ams:PA5               # filament in this slot (optional)
rotation_distance: 22.6            # mm of filament per motor turn (drive gear circumference)
microsteps: 16
# full_steps_per_rotation: 200
# enable_pin: !ams:PC3             # if it differs from [ams]'s

[ams_slot 1]
step_pin: ams:PB8
dir_pin: ams:PB7
sensor_pin: ^ams:PA6
rotation_distance: 22.6
microsteps: 16
```

Slots are numbered from 0 without gaps (`T0` … `T3`). Every slot pin needs the board's name in
front (`ams:PB4` or `ams:PB_4`): without it the pin is the **printer** board's. In front of the name,
`!` inverts, `^` pull-up, `~` pull-down. The board makes up to 20000 steps/s per motor; a speed
that needs more is refused (fewer microsteps).

## How it runs

- The `io-board` component configures the board whenever it connects and sends it a command
  every few milliseconds. If LinuxCNC or the cable goes away, the board stops and disables every
  motor after 0.1 s, and a running print is paused.
- **Load:** feed `bowden_length - approach_length` fast, then slowly until the toolhead sensor
  triggers; then the slot's motor is **released**, so the extruder pulls the filament through
  it while printing. With a buffer the motor **follows the buffer** instead (below). **Unload:** wind `unload_length` back, the sensors must be clear.
- A slot with a sensor that sees no filament is "empty" and cannot be loaded; a slot without a
  sensor counts as loaded (the toolhead sensor decides).
- With a nozzle below the extruder's `min_extrude_temp`, the change is refused before anything moves.
  A machine generated before 2027-01-02 has to be generated again for this.
- A failed load or unload pauses and says whether the motor failed (with the error code: 1 no such motor,
  2 E-stop, 3 aborted, 4 the board did not answer or the motor did not start, 5 the motor is busy) or the
  toolhead sensor disagrees. Resume retries; it winds only what is still missing.
- After an interrupted change the loaded slot is *unknown*: Load and Unload are off until you say on the
  card which slot is loaded.
- A tool change typed or clicked while X or Y is not homed homes these two first. Z is not homed:
  a print may be on the bed.
- The card shows "AMS", only the configured slots and no dryer; the console's `AMS_FEED` /
  `AMS_RETRACT` move a slot by hand, the drying commands are refused.
- Without the board (no HAL, or `LINUXCNC_UI_ACE_SIM=1`) the backend runs a simulated one.

## E-stop

In E-stop the AMS stops at once: LinuxCNC takes away the board's enable (`io-ams.enable`), and the
board halts every motor and switches its drivers off. This runs in HAL and does not need the UI.
Until E-stop is reset the board refuses every move, and the card says *E-stop: the AMS is stopped*.

- **A tool change that was running is aborted**, like the rest of the program. If filament was
  moving, the loaded slot is then unknown: check it and set it on the card before the next change.
- **After the reset** nothing is fed by itself. If feed assist was on, the loaded slot's motor
  follows the extruder again (the card shows *following*); `M644 P0` switches that off.
- **Machine off** without E-stop does not stop the AMS: the card can still move a slot.
- **Cable or LinuxCNC gone:** the board stops by itself after 0.1 s.

The AMS board has no E-stop input of its own; an `enable_input` in `[ams]` is refused. If you want
the motors to lose power as well, set `enable_output` to a pin of the **printer's** board. It is on
while LinuxCNC is out of E-stop and off in E-stop. Let it switch a relay or MOSFET in the AMS motor
supply that is open while the pin is off, so a cut wire also stops the motors. A board pin cannot
drive a relay coil directly: use a driver module, and join the grounds.

After adding `enable_output`, generate the machine again and restart LinuxCNC.

## Buffer

A buffer between the AMS and the toolhead lets the AMS feed as the extruder pulls instead of the
extruder dragging the filament through a released motor. LinuxCNC runs the loop in realtime
(the `ams_feed` component): the loaded slot's motor follows the extruder, and the buffer corrects it.

Give the sensor its own section and name it in `[ams]`:

```ini
[analog_input ams_buffer]          # or [input_pin ams_buffer] for a switch
pin: ams:PC5

[ams]
buffer: ams_buffer
buffer_neutral: 0.5
buffer_tension: 0.9
buffer_limit: 50
```

- **Analog** (`[analog_input]`, e.g. the FYSETC PSF's linear Hall sensor): calibrate
  `buffer_neutral` (at rest) and `buffer_tension` (pulled fully) from the *buffer* reading on the
  AMS card; the I/O card shows the same value. Feed the sensor from **3.3 V**: the ADC takes
  3.3 V at most. On a Creality V4.3.1 the thermistor inputs `PC5` (TH0) and `PC4` (TB) are
  ADC pins; their pull-up resistor shifts the reading, which the calibration absorbs.
- **Digital** (`[input_pin]`): the card shows *tension* or *slack*. On means tension; if yours is
  the other way round, invert the pin with `!`.
- **Safety:** if the buffer stays at full tension for `buffer_limit` mm (a jam, the spool ran
  out), the print is **paused**.

After changing these, generate the machine again and restart LinuxCNC.

## Filament in the slots, and the slicer

Under each slot the AMS card shows what is in it. Tap it to enter the **type** (PLA, PETG, …; pick
one or type your own), the **colour**, a brand or note, and the **nozzle and bed temperature**.
A known type fills in usual temperatures; 0 leaves them to the slicer. This is information
for the slicer only: it heats nothing and does not change a running print. It is kept over a
restart; change it when you change the spool.

**OrcaSlicer** (2.3.2 or newer) reads it with its filament sync:

1. Set the printer's **Printer Agent** to **Moonraker**: in 2.3.2 in the printer connection
   dialog (the Wi-Fi symbol beside the printer), in newer versions in the printer settings,
   *Basic information → Advanced* (switch the settings mode to Advanced to see it).
2. Keep the host type **OctoPrint**, the hostname and the API key as they are
   ([Programs and slicers](programs.md)): uploads still use them.
3. Press the **sync** button in the *Filament* section of the sidebar. T0 … T3 become the slicer's filaments
   1 … 4, with type and colour.

A slot whose sensor sees no filament, or that has nothing entered, is shown as empty. The sync also
works while LinuxCNC is off; the sensors are unknown then, so every slot shows what was entered.
OrcaSlicer picks its *generic* preset of the type; choose your own preset afterwards if you have one.
PrusaSlicer and Cura have no such sync.

## Step by step: M-codes and macros

`M640 P<n>` (and the slicer's `T<n>`) runs the whole change: lift, cut, park, the hand-over,
push to the nozzle, purge, back. To change what a load, an unload or the whole change does, make your own version of its file
({ref}`own-m-codes`). To build your own change, the backend half is also available
as single steps. None of them moves the axes; a failed step pauses with a message, and Resume
tries the same step again (as for M640). An unknown loaded slot (a change
was aborted while filament moved) refuses `M640`, `M641` and `M642` until you set the slot on the AMS card.
The steps tell the UI which slot is loaded with `M187 P<slot>` (-1 none, -2 unknown); do the
same in a change of your own that moves filament with `o<io_move>`. A second motor can run at the same time,
e.g. to wind the spool up while unloading: {doc}`macros`.

| M-code | Console | Macro | What it does |
| --- | --- | --- | --- |
| `M641` | `AMS_UNLOAD` | `m.ams.unload()` | wind the loaded slot back (cut / pull it out of the extruder first) |
| `M642 P<n>` | `AMS_LOAD INDEX=<n>` | `m.ams.load(n)` | feed to the toolhead sensor, then feed assist / the buffer; refused while another slot is loaded |
| `M643 P<n>` | `AMS_FEED_TO_SENSOR INDEX=<n>` | `m.ams.feed_to_sensor(n)` | feed to the toolhead sensor only (not marked loaded) |
| `M644 P1` / `P0` | `AMS_ASSIST ON=1` / `0` | `m.ams.buffer(True / False)` | feed assist / the buffer for the loaded slot on / off |
| | `AMS_FEED` / `AMS_RETRACT INDEX= LENGTH= SPEED=` | `m.ams.feed(n, mm, mm_s)` / `m.ams.retract(...)` | move a slot's filament |

In a Python macro (`macros/<name>.py`) there are also `m.ams.change(n)`, `m.ams.state()`,
`m.ams.current()`, `m.ams.wait_idle()`, `m.sensor("<input_pin>")`,
`m.wait_sensor("<input_pin>", True, timeout=…)`, `m.pause("<message>")`, and the heaters
(`m.heater`, `m.temp`). Every one of these goes through the same backend code, so the E-stop
gate applies everywhere: during E-stop a call raises `MacroError`.

```python
def run(m):
    m.heater("extruder", 230)
    m.mdi("G53 G0 X10 Y250")           # park
    m.ams.unload()
    m.ams.load(m.args[0] if m.args else 0)
    m.wait_until(lambda: m.temp("extruder") > 225, timeout=300)
    m.mdi("G91 G1 A60 F600 G90")       # to the nozzle and purge
```
