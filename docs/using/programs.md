# Programs and slicers

The **Files** page has three tabs, switched at its top:

- **Programs** lists `nc_files/`: upload, preview (slicer thumbnail, toolpath), load, run (once loaded), rename,
  move (drag an entry onto a folder), delete. The toolpath preview draws the **working moves
  only**: in a print every move that extrudes, in a CNC program every move but `G0`. Arcs
  (`G2` / `G3`) are drawn round to within 0.01 mm.
- **Timelapse**, below.
- **Statistics**, below.

## Sending from a slicer

The machine answers the OctoPrint API slicers support:

- **OrcaSlicer / PrusaSlicer** — Printer → *Physical printer*, host type **OctoPrint**,
  hostname `http://<machine-ip>`, a slicer API key ([Accounts](accounts.md): account menu → Slicer API keys).
- **Cura** — the **OctoPrint Connection** plugin, the machine's IP, port 80, a slicer API key.

*Upload* stores the file; *Upload and print* also loads it into LinuxCNC (while it runs).
The slicer gets its answer at once, also for a long print: the file is converted in the
background (below), and the load or start follows when it is converted. A file whose
conversion failed is not loaded; sending the same file again while it still converts is refused.

With an AMS, OrcaSlicer can also read which filament is in which slot:
[Filament in the slots](ams.md#filament-in-the-slots-and-the-slicer).

**Starting from the slicer** — switch on **Settings → Slicer → Start prints sent from the
slicer**, and *Upload and print* starts the print like the Start button: the file's `G28` /
`G29` (homing, levelling) run first, then the program. The machine must be on and idle; a
machine that is off, unhomed or busy only loads the file (the console says why). Off by default:
then nothing is ever started from the network.

**Power on for the job** — with **Settings → Slicer → Power on for the job, off when done** as
well, the print does not need the machine on: it releases the E-stop and switches the machine on
(an E-stop that does not release — the MCU link, an external switch — refuses the start), runs
the print, and switches the machine off once the G-code ended. It also switches off when the
print is stopped or fails, or does not start at all. An E-stop pressed during the print stays an
E-stop. Both Slicer settings are the admin's.

The slicer's API key is an account's (**Copy API key** in the account menu, see
[Accounts](accounts.md)): starting needs a login that may run programs, and *Power on for the job*
one that may switch the machine on.

## What the converter changes

The conversion runs in the background: the upload returns at once and the file list shows the
file as *converting…* until it is stored (a large print takes some seconds, more on a small host
such as the BTT CB1); then the console reports it ready and it can be loaded. A file whose
conversion failed is listed as *conversion failed* — the tooltip says why — for ten minutes.
Conversions run one at a time, each in a low-priority process of its own, so a big upload
never slows the machine or the rest of the UI; further uploads wait as *converting…*.

A `.gcode` upload is converted for LinuxCNC and stored as `.ngc`:

| Slicer G-code | Becomes |
|---------------|---------|
| `E` on a printing move (X / Y / Z with E) | on a Remora machine: the move **without** `A`, and before it `M67 E0 Q<mm filament per mm of path>` when the ratio changes (velocity extrusion, below); otherwise `A` |
| `E` alone (retract, unretract, loading) | `A`, always absolute (`M82` / `M83` / `G92 E` handled); the file starts with `G92.1` / `G92 A0`, so every print starts at A0 wherever the last one left the extruder |
| `M104 S200 T1`, `M140`, `M109`, `M190`, `M106 S255`, `M107` | `P` / `Q` form; a bare `M106` is `M106 P255` |
| `M106` / `M107` for a fan the machine does not have | commented out |
| `G4 S2` / `G4 P500` (ms) | `G4 P2` / `G4 P0.5` |
| `M117 text` | `(MSG, text)` |
| `G28` / `G29` in the start G-code | run before the program (homing routine, levelling) |
| `Z_TILT_ADJUST`, `BED_MESH_CALIBRATE [ADAPTIVE=1]` in the start G-code | run before the program; `ADAPTIVE=1` probes only the print's area |
| `LINE_PURGE` / `ADAPTIVE_PURGE` (KAMP) | a purge line just in front of the print (`[adaptive_purge]`, below) |
| `G28 X` later (parking) | a move to the home position |
| `start 60 215`, `PRINT_START BED=60 EXTRUDER=215` | `o<start> call [60] [215]` when `macros/start.ngc` exists |
| `SET_LED …`, `M150 …` | the LED M-code |
| an M-code LinuxCNC does not know (`M84`, `M73`, …) | commented out with the reason |
| a line over 252 characters | cut to 249 + `...` (LinuxCNC's line limit) |
| a bare `G10` / `G11` (firmware retraction) | the `[firmware_retraction]` move on A |
| `M221 S95` (flow) | `M184 P95` |
| `SET_GCODE_OFFSET Z_ADJUST=-0.02` | `M185 P-0.02 Q1` (the live Z offset) |
| `M600` | kept: the machine's filament change |
| labelled objects (`EXCLUDE_OBJECT_START`, `M486`, `; printing object`, `; OBJECT_ID:`, Cura's `;MESH:`) | each object's part wrapped so it can be excluded during the print |
| `M73 P R` (progress) | kept as a comment: the card's *Slicer* progress |
| no `M2` / `M30` | `M2` appended |
| a run of short printing moves (a curved wall as 0.1–0.3 mm lines) | merged into longer lines, below |

Typed into a `.ngc` in the editor, `BED_MESH_CALIBRATE`, `Z_TILT_ADJUST` and `LINE_PURGE` are
converted the same way when you save it.

### Short moves merged

Slicers write curved walls as hundreds of very short lines (the model's mesh facets; arc fitting
rarely fits an outer wall). LinuxCNC 2.9 cannot round the joint between two such short lines
and takes it nearly stopped, and the nozzle leaves a small bump on the wall at every such joint.

The converter therefore merges a run of consecutive printing moves into one line when every
point of the slicer's path stays within **0.02 mm** of it (**Settings → Slicer → Merge short
moves within**, 0 to 0.05 mm; 0 merges nothing). The merged line carries the run's
whole extrusion, so the amount of plastic is the same. A run ends at anything that is not a
plain printing move: a comment (feature, layer or object change), a travel, retraction or Z
move, a new feed rate, an arc, a change of line width (extrusion per mm), or a turn back. The
log lists how many moves were merged.

The generated `machine.ini` helps LinuxCNC with the joints that are left: every program runs
with `G64 P0.05 Q0.02` (a corner may be rounded by up to 0.05 mm), and `[TRAJ]` sets
`ARC_BLEND_KINK_RATIO = 0.5`, `ARC_BLEND_OPTIMIZATION_DEPTH = 200` and
`ARC_BLEND_GAP_CYCLES = 1` (LinuxCNC's defaults 0.1 / 50 / 4), so a small kink between short
lines is taken at speed rather than nearly stopped. Regenerate the machine to get them.

Upload a file again after an update to get the current rules.

## Velocity extrusion

LinuxCNC's trajectory planner does not blend corners or look ahead across moves that also move
an A axis — and the extruder is A. Printed that way, every wall and curve ran as a string of
small stops, worse the faster the print. So on a Remora machine (the extruder through the
`extruder` component) uploads are converted for **velocity extrusion**:

- a printing move is a plain X / Y / Z move (`G1`, `G2`, `G3`), and LinuxCNC blends and looks
  ahead as on a mill;
- the extrusion per mm of path goes before it, `M67 E0 Q<ratio>` (only when it changes; arcs
  use their real length, Z counts, a wipe has a negative ratio); the extruder component moves
  the extruder at ratio × path speed × flow, with pressure advance and the input shapers' time
  alignment as before;
- it only extrudes during feed and arc moves of a running program — never during a rapid, a
  probe move, a jog or an MDI move — and `M67 E0 Q0` comes before every travel, Z hop,
  retract, filament change and the end; an abort resets it (`on_abort.ngc`);
- retracts and other extruder-only moves stay `A` moves;
- a new ratio within 2 % of the current one writes no `M67` (most of the slicer's changes are
  its own rounding), as long as the filament this adds or misses stays within 0.005 mm over the
  whole file.

A file converted this way starts with `; LINUXCNC_UI_VELOCITY_EXTRUSION`. It needs the updated
HAL components and a regenerated machine: on a machine without them **Start refuses** it
(otherwise it would not extrude at all). **Re-upload** files converted before the update to get
the smooth motion.


## Timelapse

Every print is recorded with the default camera (Settings → Camera), unless **Record every
print** (Files → Timelapse; the machine-wide setting `timelapse.enabled`) is switched off. A
frame is taken:

- **at the slicer's own timelapse frames** when the file has them (`TIMELAPSE_TAKE_FRAME`,
  `M240`, Bambu's `M971 S11`): the converter turns each into a 1 s dwell (`G4 P1`, marked
  `[timelapse frame]`) and the frame is taken while the head stands there — where the slicer's
  layer-change G-code put it;
- else **at every layer change** (`;LAYER_CHANGE`, `; CHANGE_LAYER`, `;LAYER:<n>`): the head
  is not moved, the frame shows the print as it is;
- else (a file with neither) **every 30 s**;

and one last frame of the finished part. When the print ends, **ffmpeg** (installed by
`install.sh`; on an older install run `sudo apt install ffmpeg` once) renders an MP4 at 30 frames/s; without it the page plays the frames themselves.

The tab shows the **last three prints** on top, newest first: a new print drops the oldest of
them. **Save** (the disk icon) keeps one: it moves to the **Saved** list below and stays until
it is deleted. The recordings live in `backend/data/timelapse/<date>-<file>/`. A print without
a camera records nothing.

## Statistics

Files → Statistics counts every print started from the UI (Start, or a slicer's *upload and
print*) once it ends:

| Result | When |
|--------|------|
| Completed | the program ran to its end |
| Cancelled | Stop |
| Aborted | E-stop, or the machine switched off before the end |
| Failed | it stopped before the end otherwise (an error) |

The totals show the prints, the success rate, the print time, the filament and the longest
print. The filament is the converted file's own figure (the extruding moves' sum, written by
the converter as `; LINUXCNC_UI_FILAMENT_MM:`), counted in proportion for a print that did not
complete. Files converted before this was added show no filament. The history is stored in
`backend/data/job_history.db`; the page removes a single row (the bin) or clears the history.
