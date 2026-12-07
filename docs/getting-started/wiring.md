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

On the board itself, EXP is not a pin header but an 18-contact FPC connector, so the table
above needs an FPC breakout to take jumper wires.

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

The 40-pin positions are the CB1's (chip select and reset on GPIOs, as in
`machine_config/profiles/m8p_sb2209_minimal.cfg`); on a CM4 / Pi use CE0 (24) for chip select
instead.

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
