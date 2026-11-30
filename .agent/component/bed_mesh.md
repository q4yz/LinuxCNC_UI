# Component: Bed mesh (`[bed_mesh]`)

> **Implemented status:** Z compensation from a probed mesh through the
> realtime Remora-m8p `bedmesh` HAL component (`LinuxCNC/Components/
> BedMesh/bedmesh.comp`, installed by `scripts/install_hal_components.sh`):
> every servo period the mesh height under the commanded X / Y, added in the
> Z joints. Code: `BedMeshHalMapper`, `BedMeshWebguiMapper`, `BedMeshLoader`
> (machine: the active mesh into the component), `BedMeshService` (system:
> files; machine: on / off pin), the Bed Mesh page (`BedMeshView.vue`).
> Tests: `test_bed_mesh.py`, `test_bed_mesh_loader.py`, `test-bed-mesh-ui.ts`,
> Remora-m8p `LinuxCNC/Components/BedMesh/test`.
>
> It replaced the userspace `compensation` script: 50 ms updates from
> halui's work-coordinate position, applied as Z's external offset at 20 %
> of Z's speed, reached Z 10-30 mm after the nozzle had passed (top layers
> squashed one way, starved the other; the same corner squished every print).

## 1. INGESTION (Hand-Written CFG)

```cfg
[bed_mesh]
probe_count: 3, 3      // (Optional) probe grid X, Y — or one value for both; >= 3, default 3, 3
mesh_min: 10, 10       // (Optional) probed area X, Y where the probe touches (the nozzle goes [probe] x_offset, y_offset away); default the X / Y travel
mesh_max: 190, 190
speed: 50              // (Optional) XY travel between points, mm/s, default 50
horizontal_move_z: 5   // (Optional) machine Z between points, default 5
probe_speed: 5         // (Optional, not Klipper) G38.2 feed, mm/s, default 5
zero_reference_position: 100, 100  // (Optional) the mesh is 0 here (bilinear); default: raw heights
```

Klipper's other `[bed_mesh]` keys (`fade_*`, `algorithm`,
`mesh_pps`, ...) are not accepted yet. Probing needs a `[probe]`.

## 2. hardware.json

```json
"bed_mesh": { "probe_count": [3, 3] }
```

`null` without `[bed_mesh]`.

## 3. COMPILATION

machine.hal (`BedMeshHalMapper`), spliced into every Z joint like Z tilt
(motion -> Z tilt -> bed mesh -> driver):

```hal
loadrt bedmesh names=bed-mesh
loadrt offset names=zmesh-0[,zmesh-1 ...]
addf bed-mesh servo-thread                       # after the motion controller
addf zmesh-0.update-output servo-thread          # feedback right after the driver read
setp bed-mesh.max-rate 5                         # mm/s: on / off / a new mesh never jumps Z
net bed-mesh-x axis.x.pos-cmd => bed-mesh.x      # machine coordinates
net bed-mesh-y axis.y.pos-cmd => bed-mesh.y
net bed-mesh-z-homed joint.<z>.homed => bed-mesh.homed   # no offset while Z homes
net bed-mesh-offset bed-mesh.offset => zmesh-0.offset ...
net j<z>pos-cmd joint.<z>.motor-pos-cmd => zmesh-0.in      (the driver gets zmesh-0.out)
net j<z>pos-fb zmesh-0.fb-out => joint.<z>.motor-pos-fb   (from the driver's feedback)
```

`offset` is bilinear between the grid points, the edge value outside the
grid. webgui_connections.hal (`BedMeshWebguiMapper`): `webgui.bed-mesh-enable`
-> `bed-mesh.enable` and the load pins (`load-index`, `load-value`,
`load-strobe`, `nx`, `ny`, `x-min` ... `y-max`, `commit`). Z's external offset
(`PauseInspectWebguiMapper`) is the Pause & Inspect lift and the live Z
offset alone.

`BedMeshLoader` (machine backend) checks `bed_mesh_active.txt` every second
and loads it when it changed or the component has no mesh (LinuxCNC just
started): one point per servo period, then the grid and a commit; the
component takes the whole mesh over at once and ramps to it. At most 400
points (20 x 20).

## 4. MESHES (runtime)

- `machine_config/bed_meshes/<name>.txt`: one `x y z` line per probe
  point on a regular grid (gridprobe format), git-ignored.
- `machine_config/bed_mesh_active.txt`: the selected mesh, first line
  `# mesh: <name>`. `BedMeshLoader` loads it into the component when it
  changes. Generating a `[bed_mesh]` machine creates a flat mesh
  named `flat` over `probe_count` and the X / Y limits if none is active.
- `/api/v1/modules/bedmesh` (system service): list, read, save, create
  (flat), delete (not the active one), activate.
- `/api/v1/bedmesh/enable` (machine backend): `webgui.bed-mesh-enable`.


Console: every probed point (X, Y, height), the zero reference and each
mesh row under DEBUG; one INFO line when the mesh is saved and active
(its range).

## 5. PROBING (`BED_MESH_CALIBRATE`)

`backend/machine/services/motion/BedMeshProbeService.py`, the same MDI probe
moves as Z tilt (`services/motion/Probing.py`): X, Y and Z homed, compensation
switched off (`bed-mesh.offset` back to 0), then per point of `probe_count` over
`mesh_min` ... `mesh_max` — a zig-zag, row by row — `G53 G1 X Y`,
`G91 G38.2` down to `[stepper_z] position_min` (relative from the travel height: LinuxCNC allows `G53` only with `G0`/`G1`), `G90`, the height from
`stat.probed_position`, back to `horizontal_move_z`. The heights (less
the one at `zero_reference_position`) are saved as
`bed_meshes/<profile>.txt`, made the active mesh, and compensation is
switched on (`BedMeshLoader` loads it). A probe that does not trigger
stops it, nothing is saved, compensation is as it was.

Run it with:

* `BED_MESH_CALIBRATE [PROFILE=<name>]` (default `default`) in MDI, a
  `.py` macro (`m.mdi`) or the `[homing_override]` routine;
* the Bed Mesh page's "Probe mesh" (the name field is the profile);
* `POST /api/v1/bedmesh/calibrate {"profile": "..."}`, `GET` for "running";
* `G29` (MDI, or a print's start G-code): `Z_TILT_ADJUST` when the
  machine has `[z_tilt]`, then `BED_MESH_CALIBRATE` (`LevelingService`).

Z = 0 is wherever Z was homed: with Z homed on the probe the raw heights
are already relative to that point; otherwise set
`zero_reference_position` to the point Z = 0 was set at.
