# MCU: slow USB IO board (`io_board`)

> **Implemented status:** a board running the Remora node firmware
> (Remora-m8p `Firmware/FirmwareSource/Remora-OS6/ams/AMS_PROTOCOL.md`) on a
> USB serial link. One userspace HAL component per board,
> `backend/common/io_board/component.py`, owns the port. Router:
> `IoBoardRouterMapper` (`backend/system/services/halcompiler/mcus/`).
> Tests: `backend/common/tests/test_io_board.py` (component, against
> `io_board.sim.SimulatedNode`), `backend/system/tests/test_io_board_config.py`
> (config -> HAL).

## 1. INGESTION (Hand-Written CFG)

```cfg
[io_board ams]                 // the name prefixes its pins: ams:PB4
serial: /dev/serial/by-id/usb-...   // required: the USB serial device
baud_rate: 115200              // (Optional) default 115200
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
| `STEP` + `DIR` (+ `ENABLE`) of one owner | `MOTOR` (8), move-based | `io-<board>.<owner>.*` |

Anything else (PWM, analog, LEDs, accelerometer) is `IoBoardPinError`.
`<pin>` is the pin id in lower case (`pb4`). Modifiers are applied on the
board: `!` inverts (inputs, outputs, motor dir; an enable without `!` is
active high), `^` / `~` pull up / down.

## 3. HAL

```hal
loadusr -Wn io-ams <venv>/bin/python <root>/backend/common/io_board/component.py \
    --name=ams --serial=/dev/serial/by-id/... --baud=115200 \
    --input=pa1=PA_1:3 --output=pb4=PB_4:0 --motor=slot1=PA_0,PA_1,PC_3:1
net door-in   <= io-ams.pa1.in
net light-out => io-ams.pb4.out
```

No `addf`: the component polls the board every 50 ms (`--period`). The
component name is `io-<board>` with `_` -> `-` (HAL pin prefixes split at
the first `.`). A board with no pins routed to it is not started.

Component pins besides the per-pin ones: `connected` (out), `halt` (in, a
rising edge stops every motor). Motor pins: in `steps` (s32, relative),
`speed`, `accel` (steps/s, steps/s²), `stop-input` (s32, input index or -1),
`stop-level`, `start` (rising edge: `MOVE`), `stop`, `enable`; out
`position`, `moving`, `done`, `on-input`, `enabled`, `error`.

## 4. LINK

* Configured at every connect and after `! boot` (`CLEAR` ... `COMMIT`).
* Every command is retried 3x with the same sequence number (a lost reply
  is not executed twice).
* The board goes to `safe` after 1 s without a command (motors stop and
  disable, outputs at their safe level); the component re-sends outputs
  and enables then.
* Link lost: `connected` 0, every input reads Low, motors `moving` /
  `enabled` 0; it reconnects every second. The machine must be safe at Low.
