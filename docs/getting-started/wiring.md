# Hardware wiring

:::{admonition} Placeholder
:class: warning
Wiring diagrams are to be added: the images below are placeholders.
:::

## BTT Manta M8P (V1.0 / V1.1 and V2.0)

The CM4 / CB1 slot on the M8P has no SPI connection to the board's MCU: the link to the
Remora firmware is made with jumper wires from the 40-pin header to **EXP2**. The EXP2 pins are
the same on the V1 and the V2 (only the MCU pins behind them differ). Remove any display from
EXP1 / EXP2, keep the wires short, and leave EXP2 pin 8 (the MCU's hardware reset) unconnected.

### With a CM4 / Raspberry Pi

| Signal | CM4 / Pi 40-pin header | M8P EXP2 | MCU pin V1 | MCU pin V2 |
|---|---|---|---|---|
| MOSI (GPIO10) | 19 | 6 | PB11 | PE14 |
| MISO (GPIO9) | 21 | 1 | PB14 | PE13 |
| SCLK (GPIO11) | 23 | 2 | PB13 | PE12 |
| CE0 (GPIO8) | 24 | 4 | PB12 | PE11 |
| Reset (GPIO25) | 22 | 3 | PF7 | PE15 (`board_reset_pin`) |
| GND | 25 | 9 | GND | GND |

```
loadrt remora-spi SPI_clk_div=64 PRU_base_freq=40000 ...
```

### With a BTT CB1

The CB1 has SPI1 on the same header pins as a Pi, but **header pins 24 (CE0) and 22 (GPIO25)
are not connected** on the CB1: chip select and reset go to free GPIOs, which `remora-spi` is
told about.

![M8P V1.1: CB1 40-pin header wired to EXP2](../../images/M8P_V1.1_wired.png)

| Signal | CB1 40-pin header | M8P EXP2 |
|---|---|---|
| MOSI | 19 (PH7) | 6 |
| MISO | 21 (PH8) | 1 |
| SCLK | 23 (PH6) | 2 |
| Chip select | 15 (PC10) | 4 |
| Reset | 13 (PC12) | 3 |
| GND | 25 | 9 |

```
loadrt remora-spi PRU_base_freq=40000 SPI_freq=1000000 spi_cs_pin=PC10 reset_pin=PC12
```

Header pin 17 is 3.3 V, not a GPIO: chip select there stays high and the link never comes up.
SPI1 needs spidev enabled by a device tree overlay (see the Remora-spi component's README).
On a CB1 V2.1 port C runs at 1.8 V: pick two free 3.3 V GPIOs on another port there and give
their names (e.g. `PH9`) as `spi_cs_pin` / `reset_pin`.

The firmware's debug console is on EXP2 pin 7 (TX, 115200 baud); on the V2 RX is EXP1 pin 1.

On the V2.0 board, EXP1 / EXP2 are not pin headers: EXP is one 18-contact FPC connector, so
on the V2.0 the EXP2 tables above need an FPC breakout to take jumper wires.

### Alternative: jumpers on the V2.0's pin headers

The SPI pin header next to the 40-pin header carries the H723's SPI3, and two neighbouring
headers have a spare GPIO and a UART TX, so the link can be wired with plain jumpers:

![M8P V2.0 wired to the 40-pin header with jumpers](../../images/m8p_v2_jumpers.png)

| Signal | 40-pin header | M8P V2.0 header | MCU pin |
|---|---|---|---|
| GND | 25 | SPI, GND (next to 3.3V) | GND |
| MISO | 21 | SPI | PC11 |
| SCLK | 23 | SPI | PC10 |
| MOSI | 19 | SPI | PC12 |
| Chip select | 15 | SPI | PA15 |
| Reset | 13 | RGB, middle pin | PD15 (`board_reset_pin`) |
| Debug console (RX on the Pi) | 10 | TFT | PA9 (USART1 TX) |

The wiring stays the same with a CB1, CB2 or CM4 in the slot: pins 19 / 21 / 23 carry an SPI
bus on all three, and pins 15, 13 and 10 are free GPIOs and a UART RX. Only the host side of
the configuration changes:

| 40-pin header | Use | CB1 (H616) | CB2 (RK3566) | CM4 / Pi |
|---|---|---|---|---|
| 19 / 21 / 23 | MOSI / MISO / SCLK | SPI1: PH7 / PH8 / PH6 | SPI1 M1: GPIO3_C1 / GPIO3_C2 / GPIO3_C3 | SPI0: GPIO10 / GPIO9 / GPIO11 |
| 15 | Chip select (`spi_cs_pin`) | PC10 | GPIO1_A1 (gpiochip1, line 1) | GPIO22 |
| 13 | Reset (`reset_pin`) | PC12 | GPIO1_A0 (gpiochip1, line 0) | GPIO27 |
| 10 | Debug console RX | UART RX | UART2_RX_M0 | UART0 RX (GPIO15) |
| 25 | GND | GND | GND | GND |

- **CB1:** chip select and reset on GPIOs, as in `machine_config/profiles/m8p_sb2209_minimal.cfg`
  (`/dev/spidev1.0`, spidev overlay).
- **CB2:** SPI1 M1 has to be enabled with a device-tree overlay first; the spidev name follows
  from it. Its hardware chip select, SPI1_CS0, is on pin 16 (pin 24 is a plain GPIO on the CB2).
  UART2 is usually the kernel's serial console, so free it before using pin 10.
- **CM4 / Pi:** `spidev0.0`. Chip select can also stay in hardware: move the yellow wire to CE0
  (pin 24), as in the EXP2 table above. Pin 10 needs `enable_uart=1` and the serial console off.

The CB2 pins are from BTT's 40-pin table for the BTT Pi 2 (the CB2 is pin-compatible with the
CM4). Check how the `remora-spi` driver expects a non-Allwinner `spi_cs_pin` / `reset_pin`
(line number or name, with `spi_cs_chip` / `reset_chip`) before relying on these values.

:::{admonition} Needs a firmware build for SPI3
:class: warning
The stock Remora-m8p `MANTA8_V2` firmware listens on SPI4 (EXP), so this wiring only works with a
build that uses SPI3 (SCK PC10, MISO PC11, MOSI PC12, NSS PA15). The reset pin is only
configuration: `board_reset_pin: PD15`. The debug console on PA9 needs the build's console moved
to USART1; leave the wire off if you don't use it. The TFT header's "Reset" pin is the MCU's
hardware reset: leave it unconnected.
:::

## BTT Octopus with a Raspberry Pi

The Pi talks to the Octopus over SPI: *(placeholder: which header pins, the cable)*.

*(placeholder image: Octopus and Raspberry Pi with the SPI connection)*

Next: {doc}`config`.
