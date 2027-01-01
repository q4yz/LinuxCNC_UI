# MCU: slow USB IO board (`io_board`)

> **Implemented status:** a board running the Remora node firmware
> (Remora-m8p, `REMORA_SERIAL_NODE`: the CAN node protocol,
> `drivers/can/CAN_PROTOCOL.md`, in `serialFrame.h` frames) on a USB serial
> link. One userspace HAL component per board, the C program `io-board`
> (Remora-m8p `LinuxCNC/Components/IoBoard`, built by
> `scripts/install_hal_components.sh`), owns the port. Router:
> `IoBoardRouterMapper` (`backend/system/services/halcompiler/mcus/`).
> Tests: Remora-m8p `IoBoard/test/run.sh` (against the firmware's own node
> logic), `backend/system/tests/test_io_board_config.py` (config -> HAL).

## 1. INGESTION (Hand-Written CFG)

```cfg
[io_board ams]                 // the name prefixes its pins: ams:PB4
serial: /dev/serial/by-id/usb-...   // required: the USB serial device
baud_rate: 250000              // (Optional) leave it out: fixed in the firmware
board: Creality V4.3.1         // (Optional) free-form name

[mcu ams]                      // the same board, written as an MCU
connection: io_board
interface: /dev/serial/by-id/usb-...
```

The name is `[a-z][a-z0-9_]*`. `[io_board NAME]` and `[mcu NAME]` share one
name space (both are `mcus[]` in `hardware.json`).

## 2. CAPABILITY

**Class C — I/O only.** A joint on it is `E_MOTION_ON_IO_MCU`. It carries:

| Request role | Board | HAL |
|---|---|---|
| `DIGITAL_IN`, `ENDSTOP` | `INPUT` (16) | `io-<board>.<pin>.in` / `.in-not` |
| `DIGITAL_OUT` | `OUTPUT` (8) | `io-<board>.<pin>.out` |
| `ANALOG_IN` | `ANALOG` (4) | `io-<board>.analog.<pin>` (0 ... 1) |
| `STEP` + `DIR` (+ `ENABLE`) of one owner | `MOTOR` (8), move-based | `io-<board>.<owner>.*` |

Anything else (PWM, analog, LEDs, accelerometer) is `IoBoardPinError`.
`<pin>` is the pin id in lower case (`pb4`). Modifiers are applied on the
board: `!` inverts (inputs, outputs, motor dir; an enable without `!` is
active high), `^` / `~` pull up / down.

## 3. HAL

```hal
loadusr -Wn io-ams io-board --name=ams --serial=/dev/serial/by-id/... \
    --input=pa5=PA_5:2 --output=pb4=PB_4:0 --analog=pc5=PC_5 \
    --motor=ams-slot-0=PC_2,PB_9,PC_3:0:0:145.45:500
net door-in   <= io-ams.pa5.in
net light-out => io-ams.pb4.out
```

No `addf`: the component runs every 10 ms (`--period`). The component name
is `io-<board>` with `_` -> `-` (HAL pin prefixes split at the first `.`).
A board with no pins routed to it is not started. `--baud` is passed only
when the profile sets `baud_rate`; the default is
`SERIAL_NODE_BAUD_DEFAULT` in `serialFrame.h`, the firmware's.

Component pins besides the per-pin ones: `connected`, `rx-errors` (frames
the board received damaged), `firmware` (its git commit, u32) out; `enable`
(E-stop gate), `abort` in; with motors the `cmd.*`, `manual.*` and
`follow.*` command ports.

### Motors: one command channel, a move per motor

AMS slots have the motor ids 0 ... 3, `[io_stepper NAME]` (`IoStepperHalMapper`) 10, 11, ... in file
order; the INI has them as `[IO_STEPPER] NAME = id`. No AMS is needed.

`cmd.stop-mode` carries the operation in its tens (`core/motion_io.py`): 0 move, 10 start, 20 wait
(`cmd.speed` = timeout in s), 30 stop. The NGC side is `io_move.ngc`; `io_move_start` / `_wait` / `_stop`
call it. So the `[MOTION_IO]` map and `machine.hal` have no extra pins.

* The move and its result belong to the motor, a port only waits for them. A started move
  runs beside `io_move` and feed-follow. A second command on it is `ERR_BUSY` (5).
* Abort, E-stop and link loss end every motor's move.
* Several boards with motors: every board gets every command; `--others=` lists the
  other boards' ids (`all` on all boards but the first), which it acknowledges without a result.
  The signals of `halcompiler/signals.py` (`IO_*`) merge the answers: `done` through a flipflop (rises when all are done, falls
  when all have seen the start), errors by OR, numbers by sum. Feed-follow is on the primary board.
* Pins: every motor pin is its own (`E_PIN_CONFLICT`), but an enable pin listed in
  `[duplicate_pin_override]`; `!` must be the same everywhere (`E_SHARED_ENABLE_POLARITY`).

## 4. LINK

* Handshake: IDENTIFY, ASSIGN, then BEGIN / MODULE / END, at every connect.
  A frame without reply is sent again 5 times, 50 ms apart. A board that
  kept its number (LinuxCNC restarted) stays RUNNING or SAFE; that is
  accepted, not only PREOP.
* `connected` follows the state in the board's heartbeat, not the mere
  arrival of bytes: TRUE only for RUNNING. No heartbeat for 350 ms, SAFE
  (the board heard no command for 100 ms) or an unplugged port: FALSE,
  every input Low, the running move fails with `ERR_LINK`.
* It reconnects by itself, a replugged port included. The machine must be
  safe at Low.
* A refused configuration (e.g. a pin the board needs itself) is logged
  once and tried again every second.
