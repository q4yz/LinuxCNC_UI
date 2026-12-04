# Hardware wiring

:::{admonition} Placeholder
:class: warning
Wiring diagrams are to be added: the images below are placeholders.
:::

## BTT Manta M8P with CB1

The CB1 sits on the M8P and talks to it over SPI — no wiring between them.

*(placeholder image: M8P overview with the main connections drawn — power, motors, endstops,
heaters, thermistors, fans, CAN)*

*(placeholder image: CB1 mounted on the M8P)*

| Connection | Where | Notes |
|------------|-------|-------|
| Power | *(placeholder)* | |
| Stepper motors | *(placeholder)* | |
| Endstops | *(placeholder)* | |
| Heaters, thermistors | *(placeholder)* | |
| Fans | *(placeholder)* | |
| CAN to the toolhead | *(placeholder)* | 120 Ω termination at both ends |

## BTT Manta M8P V2.0 with a CM4 / Raspberry Pi

The V2.0 (STM32H723) has no SPI connection between the CM4 slot and the MCU on the board: the
link is made with jumper wires from the CM4's 40-pin header to EXP2, as on the V1, with
other MCU pins behind the same EXP2 pins.

| Signal | CM4 / Pi 40-pin header | M8P EXP2 | MCU pin |
|---|---|---|---|
| MOSI (GPIO10) | 19 | 6 | PE14 |
| MISO (GPIO9) | 21 | 1 | PE13 |
| SCLK (GPIO11) | 23 | 2 | PE12 |
| CE0 (GPIO8) | 24 | 4 | PE11 |
| Reset (GPIO25) | 22 | 3 | PE15 (`board_reset_pin`) |
| GND | 25 | 9 | GND |

EXP2 pin 8 is the MCU's hardware reset, leave it unconnected; no display on EXP1 / EXP2. The
firmware's debug console is on EXP2 pin 7 (TX, 115200 baud).

## BTT Octopus with a Raspberry Pi

The Pi talks to the Octopus over SPI: *(placeholder: which header pins, the cable)*.

*(placeholder image: Octopus and Raspberry Pi with the SPI connection)*

Next: {doc}`config`.
