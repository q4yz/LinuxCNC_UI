# Dashboard and page layout

The **Dashboard** and the **Running** page show panels in columns. Which panels, in which column
and order, is a setting: **Settings → Page layout**, per page. Changes save at once and are shared
by every browser.

- **1 column / 2 columns / 3 columns** (the tabs at the top): each page has all three layouts,
  each switched on or off with its checkbox (the last one on stays on). The page uses the
  widest layout that is on and still gives every column at least 420 px; the editor says from
  which page width a layout is used. When none fits, the narrowest one that is on is used and
  its columns wrap one below the other (switch *1 column* off to get that).
- **Column widths** are twelfths, like a browser grid: − / + on a column takes from or gives to
  its neighbour.
- **The round + button** in the corner adds a panel at the end of the first column. A panel can
  be added more than once.
- **Drag** a panel to order it or move it to another column; drop it on the bin that appears
  while dragging to remove it. With a mouse drag the whole card, with a finger its grip (⠿), so
  the page still scrolls by touch.

A layout saved by an earlier version becomes the two-column layout (and one column with both in
a row); three columns starts off.

| Panel | Shows |
|-------|-------|
| Machine (power) | machine state, E-STOP, POWER, RESET MCU |
| DRO | positions, homed state, Home all, macro buttons per axis |
| Jog controls | jog buttons and speed — {doc}`jogging` |
| Probing | probing cycles: edges, corners, bore / boss and pocket / block centres into the active work offset (the dropdown is the same as the DRO's); the probe's tip diameter and search feed are **Settings → Probing** |
| Tools | extruder, spindle and heater controls |
| Temperatures | readings, targets, chart |
| I/O | fans, output and input pins, analog inputs (the live reading), `[neopixel]` colours |
| Job status | the loaded program, start / pause / stop, progress |
| Axis speed | speed multiplier (feed override), max speed |
| Console | log and MDI — {doc}`console-commands` |
| Camera | the camera stream |
| Macros & NGC, M-Codes | run macros; view the M-codes or make your own version ({doc}`macros`): M100–M199 and the `.ngc` files behind `M600` and `M640`–`M644` |

The jog speed and the max speed are shown in **mm/s** or **mm/min**, as chosen under **Settings →
Machine → Speed unit** (mm/s by default; each account its own). Display only: a G-code `F` word
stays mm/min.

**The 3D toolpath viewer:**
- **Lines:** the program's lines are shaded by height (lower layers darker) and fade with
  distance from the camera, so near and far lines and the layers stand apart. Processed lines are
  pink, pending ones blue.
- **The eyes** under the view buttons (Default / Top / Front / …) show or hide a part of the view:
  an open eye is shown, a crossed-out one hidden. Each browser remembers its choice.
  - **Unprocessed path:** hidden, only the part of the program that already ran is drawn.
  - **Working area:** the outline of the axis limits (the bed) and its grid. To hide only the grid,
    use Settings → Interface → 3D Viewer.
  - **Machine:** your own machine around the print, once its parts are set up (next section).
- **Jog buttons:** in the flat views, the viewer's jog buttons and keys are locked while a
  program runs or is paused, or the machine is busy (MDI, homing, a macro).

Machine panels only appear while the machine backend is reachable (LinuxCNC running); the
console always shows — it explains why the machine is offline.

Both pages stay loaded in the background: a panel placed on both — or twice on one page — runs
that many times (for the camera, that many streams).

## Your machine in the 3D viewer

**Settings → Interface → 3D machine model** (admins): upload a model for each part of the machine
that moves on its own, and choose what moves it.

1. **Upload model** (or drop files): STL, OBJ or 3MF, up to 50 MB. STEP is not supported; export
   an STL from the CAD program. Few triangles keep a tablet or an old phone fast.
2. **Moved by:** any of **+X −X +Y −Y +Z −Z**, also several axes. None = *Static*. At X0 Y0 Z0 no
   part is moved; at Z100 a **+Z** part is 100 mm higher and a **−Z** part 100 mm lower.
3. **The print lies on this part:** tick it for the bed. The toolpath, the grid and the origins
   then move with it, so the nozzle stays on the print. Only one part can have it.
4. **Position, rotation, scale:** where the model sits when the machine is at X0 Y0 Z0. A CAD
   export in metres needs scale 1000, one in inches 25.4.
5. Move the sliders under the preview to try it. They do not move the machine.

| Part | CoreXY, bed goes down | Bed slinger |
|---|---|---|
| Frame | static | static |
| Beam | +Y | +Z |
| Print head | +X +Y | +X +Z |
| Bed (carries the print) | −Z | −Y |

The parts are stored on the machine and are the same for every browser and machine profile.

## Custom buttons

**Settings → Macro Buttons**: a button next to each DRO axis row and in the bottom-left corner of
the toolpath viewer and the camera view. Each has a name, an icon (an icon name or any text /
emoji) and a kind:

- **macro** / **ngc** — runs that macro or NGC program (not in E-stop, not while one runs).
- **UI component** — opens a panel (any the Dashboard can show) in a window. The window has no
  frame of its own: the panel's own header carries the × (close) and moves the window when
  dragged; a panel without a header gets a slim one. Clicking the button again brings the open
  window to the front.
  A window shows the same panel as the Dashboard (a camera there and in a window streams twice).

- **Output pin** — not a button but the output's own control next to the name and icon: a
  **toggle** for a switched `[output_pin]`, a **slider** for a PWM `[output_pin]` (0 … its
  `scale`) or a fan (%), a **colour picker** for a `[neopixel]` chain (the whole chain). It shows
  the machine's current value, so a change from G-code or another client shows up. Where the row
  has no room for the name, it is hidden (it stays the tooltip) and comes back when there is. The list
  comes from the running machine — with LinuxCNC stopped the dropdown is empty and keeps the
  current choice.

Leave the macro / component / output empty to hide the button.

## Dark or light, and the primary colour

**Settings → Appearance** has the theme (dark or light) and the primary colour: buttons, selected
tabs, sliders and highlights. Pick one of the six colours, or any other with the colour field next to
them. Changes show at once. The admin's choice is what everybody sees; a user can set their own.

Status colours (red, green, amber) and the STOP button stay as they are. The oscilloscope and the
file previews are dark in both themes.

## The E-stop

The **STOP** button is always in the top-right corner, over the page. A card row that passes
under it moves its buttons left so nothing is covered.

## When the device boots

The UI's system service starts LinuxCNC with the default machine when the device boots, so the
machine is ready without pressing *Start*. LinuxCNC always comes up in **E-stop**: nothing moves
or heats until the E-stop is released (by you, or by a slicer job — see
[Starting from the slicer](programs.md)). An admin switches this off in **Settings → Machine →
Start LinuxCNC with the device**. Nothing starts when no default machine is selected yet.

## Temperatures

- The unit (°C, °F, K) is a setting: **Settings → Temperature**. A target typed in °F or K is
  converted; the machine always works in °C.
- **Cool all** in the card header switches every heater off.
- When the machine leaves *on* — E-stop, power off, or a fault such as a joint following error —
  every heater target is set to 0. Turning the machine back on does **not** heat again: set the
  temperatures again (or start the print, whose M104 / M140 set them). The console says which
  heaters were switched off.
- The eye button hides a sensor from the chart.
