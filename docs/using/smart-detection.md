# Smart detection

Checks with the camera. Each has its own switch in **Settings → Smart detection** and is **off**
until you switch it on.

## Empty-bed check before homing Z

With a print still on the bed, homing Z is a crash. With this check on, every homing that includes
Z (Home all, Home Z, `G28`, a print's start) runs in this order:

1. X and Y home. The head then always stands at the same place, away from the bed.
2. The camera looks at the bed. Z has not moved towards it yet, and the bed may stand at any height.
3. Bed empty: Z homes as usual. Otherwise homing stops, a print does not start, and the UI
   shows the picture with what it found.

It also stops when it **cannot tell**: no camera, too dark, the bed not found in the picture, no
picture of the empty bed saved yet. After looking yourself, *allow the next homing* lets one homing
within 10 minutes pass without the check; then home or start the print again.

### Setting it up

The camera must be fixed and see the whole bed. It is the default camera (Settings → Camera).
Open **Calibration → Empty-bed check**, with the light on that you print with:

1. Empty the bed and press **Home X and Y**.
2. **Take picture**, tap the bed's four corners, **Save as empty bed**. If the head hides a part of
   the bed, mark it with **Ignore an area** first.
3. If the **bed moves in Z**: jog it to its lowest and its highest position and save a picture at
   each. The check works out every height between them. If the bed keeps its height, one is enough.
4. **Test now**, with the bed empty and with something small on it, at a few heights.
5. Switch it on in **Settings → Smart detection**.

Take new pictures after moving the camera or changing the print surface.

### What it cannot do

- It does not see a part in the **same colour as the bed**, or one smaller than about 0.25 % of the
  bed (11 × 11 mm on a 220 mm bed).
- It does not look before **X and Y** home. A part taller than the nozzle's height can still be hit
  by those moves. In a `[homing_override]`, lift Z before `G28 X`.
- Strong shadows, glare or other light can look like an object. Lower the sensitivity, or keep a
  light on.
- It is an aid, not a safety device.

LinuxCNC must be homed through this UI: homing from another program (AXIS, `halui`) is not checked.
