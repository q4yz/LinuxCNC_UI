# Component: Slicer G-code upload + Marlin M-codes

> **Implemented status:** converter `backend/common/core/gcode_converter.py`
> (called by `ProgramFileService.save_upload`, so the UI's upload and
> the OctoPrint-compatible slicer upload both convert), Marlin heater /
> fan M-codes: user M-code programs, shared static files in
> `machine_config/m_codes/` (`M104` … `M190`, helpers `M180`–`M183`,
> all one script; `g28.ngc`), no INI `REMAP` (`backend/system/services/machinetemplates/marlin_mcodes.py`);
> MDI / macro lines converted by `convert_mdi`; print start
> `backend/machine/services/program/PrintStartService.py`; MDI `G28` / `G29`
> (`StateService.run_mdi`); example start macro `macros/start.ngc`. Tests: `backend/common/tests/test_gcode_converter.py`,
> `backend/system/tests/test_marlin_mcodes.py`, `test_octoprint.py`.
>
> Not yet: arc blending / `G64` tolerance and other path optimisation;
> `M109 R` (wait while cooling); a toolhead's own MCU temperature.

## 1. Upload: `.gcode` -> `.ngc`

A `.gcode` / `.gco` / `.g` upload is converted and stored as `.ngc`
(the original is not kept); `.ngc` is stored as it is.

| Slicer (Marlin) | Stored (LinuxCNC) |
|---|---|
| `G1 X10 E1.5` | `G1 X10 A1.5` — `A` always absolute: `M82` / `M83` / `G90` / `G91` / `G92 E` are tracked by the converter, no `G92` offset is set (under `G91` the delta) |
| `M104 S215 T0` / `M109 S215` | `M104 P215 Q0` / `M109 P215` |
| `M140 S60` / `M190 S60` | `M140 P60` / `M190 P60` |
| `M106 S255 P1` / `M107` | `M106 P255 Q1` / `M107` |
| `G4 S2` / `G4 P500` (ms) | `G4 P2` / `G4 P0.5` |
| `M117 text` | `(MSG, text)` |
| `start 60 215`, `PRINT_START BED=60 EXTRUDER=215` | `o<start> call [60] [215]` — when `macros/start.ngc` exists, values in order; otherwise commented out |
| A bare `G10` / `G11` | the `[firmware_retraction]` A move (commented out without one); `G10 L…` stays |
| `M221 S<%>` / `SET_GCODE_OFFSET Z=` / `Z_ADJUST=` | `M184 P<%>` / `M185 P<mm> Q0` / `Q1` (user M-codes → `PrintTuningService`) |
| `M600` | kept: REMAP=M600 → `m_codes/m600.ngc` (`[FILAMENT_CHANGE]` in the INI) |
| Object labels (`EXCLUDE_OBJECT_START NAME=`, `M486 S<n>`, `; printing object`, `; OBJECT_ID:`) | each object's part wrapped in `o<exclude_N> if [#<_hal[webgui.exclude-object-K]> GT 0]` (skip branch: the non-moves, `G92 A<end>`, `F`), objects in `; LINUXCNC_UI_OBJECTS: [...]`; `G92.1` first |
| A line over 252 characters (LinuxCNC's limit: `LINELEN` 255, and `fgets` counts the `\n`) | cut to its first 249 and `...` — the cut falls in a comment; a line whose code alone is that long is commented out |
| `G28` / `G29` in the start G-code (before the first extruding X/Y move) | commented out, and listed in a first line `; LINUXCNC_UI_PRESTART: home level` — run before the program (§ 1a) |
| `G28 X` later (end G-code parking) | `o<g28> call [1] [0] [0]` — a move to the home position (`[UI_HOME]` in the INI): a program cannot home |
| `G29` later, `T0`, `M82`, `M83`, `G92 E…`, any M-code LinuxCNC does not know (`M84`, `M400`, `M201`, `M73`, …) | commented out with the reason |
| `SET_LED LED=sb RED=1 INDEX=2`, `M150 R255 U0 B0` | `M183 P<0xRRGGBB> Q<chain×100+LED>` (`neopixel.md` § 4) |
| no `M2` / `M30` | `M2` appended |

`;` comments and slicer thumbnails pass through (LinuxCNC reads `;` as a
comment).

### 1a. Before the program: the file's `G28` / `G29`

LinuxCNC cannot home (MANUAL mode) or probe (MDI) inside a program
(AUTO). "Run" on a file with a `LINUXCNC_UI_PRESTART` line therefore
first runs, on a worker, in order:

1. `home` — the `[homing_override]` routine (`homing_override.md`), or
   every joint by `HOME_SEQUENCE` without one;
2. `level` — `Z_TILT_ADJUST` (`z_tilt.md`) when the machine has
   `[z_tilt]`, then `BED_MESH_CALIBRATE` (`bed_mesh.md` § 5) when it has
   `[bed_mesh]`; a console note when it has neither (`tilt`, `mesh`,
   `adaptive_mesh`: the file's `Z_TILT_ADJUST` / `BED_MESH_CALIBRATE`);
3. `bed=<°C>` — the start G-code's M140 / M190 before its probing: the
   bed is heated to it before any probing (a mesh of the hot bed);

then starts the program (`AUTO_RUN`). The first failure stops it before
the program runs, logged in the console. "Run from line" skips them.

In MDI, `G28` / `G28 X` home (the routine when it covers the axis),
`G29` levels (as above), `Z_TILT_ADJUST` / `BED_MESH_CALIBRATE` run one
of them — the UI's meaning, not LinuxCNC's.

## 2. Start macro

`macros/start.ngc` (an example, yours to edit) is what a slicer's start
G-code `start <bed> <hotend>` calls: `#1` bed, `#2` hotend. Any
`macros/<name>.ngc` works the same way (`end`, `print_start`, …), and it
can be run from the macro panel as well.

## 3. Marlin M-codes

**M100–M199 cannot be remapped** in LinuxCNC (2.9): that range is for
*user M-code programs*, an executable named exactly like the code in
`[RS274NGC] USER_M_PATH`; a `REMAP=M104 …` line is silently ignored
("Unknown m code used: M104"). `render_ini_template` refuses one.

So every file is shared by every machine and lives in
`machine_config/m_codes/`, nothing is generated per machine:

```ini
USER_M_PATH = <repo>/machine_config/m_codes/user:<repo>/machine_config/m_codes
SUBROUTINE_PATH = <repo>/machine_config/m_codes/user:<repo>/macros:<repo>/machine_config/m_codes
```

The first match wins: `m_codes/user/` holds the operator's own versions (git ignores it), the files
beside it are defaults and read only in the UI (`MCodeFileService`).

`M104`, `M106`, `M107`, `M109`, `M140`, `M190` and the helpers
`M180`–`M183` are copies of one executable script (keep your own
M-codes off those numbers). LinuxCNC runs it as a program with `P` and
`Q` as its arguments (`-1` for a word not given) and waits until it
exits; it reads the running machine's `hardware.json` (next to
`$INI_FILE_NAME`) and acts by the name it was run as:

| Code | Does |
|---|---|
| `M104 P<°C> [Q<extruder>]` / `M109 …` | `M180` / `M181` (no `Q`: extruder 0); no `P`: an error |
| `M140 P<°C>` / `M190 P<°C>` | `M180` / `M181` with `Q-1` (the bed) |
| `M106 [P<0-255>] [Q<fan>]` | `M182` (no `P`: 255, Marlin's full speed; no `Q`: fan 0) |
| `M107 [Q<fan>]` | `M182 P0` |
| `M180 P<°C> Q<heater>` | heater target through the machine backend (`POST /api/v1/modules/tools/tools/<id>/target`) |
| `M181 P<°C> Q<heater>` | the same, then waits until `webgui.<sensor>` (`halcmd getp`) is within 2 °C below it (30 min timeout) |
| `M182 P<0-255> Q<fan>` | a part fan in % (`PUT /api/v1/modules/io/<fan>`) |

`Q`: extruder index (0 = first), `-1` = bed; fans: index of the part
fans in declaration order (a heater's placeholder fan, which shares its
pin, is never one). A machine without the heater / fan named fails the
code with "this machine has no …".

A user M-code takes `P` / `Q` only, not Marlin's `S` / `T` (in LinuxCNC
an `S` word also sets the spindle speed). Uploads are converted, and so
are MDI and macro lines (`convert_mdi`): `M104 S215 T0` -> `M104 P215 Q0`,
`M106 S128` -> `M106 P128`, `M107 P1` -> `M107 Q1`; a line already in
`P` / `Q` form is sent as it is.
