# Jogging

The **Jog controls** card has to be active before it jogs: the **first** click (or Tab, or
Numpad 5) highlights it — a blue frame and *Active* — and only then do the buttons and keys
move the machine. Clicking elsewhere, or leaving the browser window, deactivates it and stops
any jog.

| Keys | Axis |
|------|------|
| ← → / Numpad 4 6 | X |
| ↑ ↓ / Numpad 8 2 | Y |
| Page Up / Down / Numpad 9 3 | Z |
| + / − | jog speed |

A button or key jogs while it is held. The speed slider starts at the
fastest axis's limit (at most 500 mm/s).

The marks below the slider show its scale: logarithmic (slow speeds get most of the slider) or
linear, as chosen under **Settings → Machine → Jog speed slider**.

Jogging is refused while a program runs (state *Running*); a jog in progress stops when a
program starts.

## What stops a jog

A jog must end when you let go, whatever hangs:

* **Letting go** sends a stop that does not wait for other commands.
* **The browser or the network is gone:** the UI service stops the axis after 0.5 s without a
  sign of life.
* **The UI service or LinuxCNC hangs:** the *jog guard* in HAL stops the axis. It runs in the
  realtime part of LinuxCNC and needs neither of them.

If the axis still moves half a second after the guard stepped in (LinuxCNC ignores its first
signal while the overrides are locked with `M49` or `M51 P0`), the guard switches motion off.
Switch the machine on again afterwards.

The on-screen E-stop also switches motion off in HAL. LinuxCNC then reports *motion stopped by
enable input*. None of this replaces a **physical E-stop that cuts the motor power**.

The guard is part of the generated HAL: after an update, generate the machine again and restart
LinuxCNC. Try it with the motor power off: hold a jog button, unplug the network, and the
position must stop.
