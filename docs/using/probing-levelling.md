# Probing and levelling

The probe, its offsets, `[z_tilt]` and `[bed_mesh]` are set up in the profile
({doc}`../getting-started/config-reference`). The commands run in the console.

## PROBE_ACCURACY

```text
PROBE_ACCURACY [SAMPLES=10] [SAMPLE_RETRACT_DIST=2] [PROBE_SPEED=5]
```

Probes the same spot `SAMPLES` times. Each sample is logged under *Debug*, the result —
maximum, minimum, range, average, median, standard deviation — under *Info*. Z must be homed.
The result also says how the samples were taken (one or two passes, the board's latch or
LinuxCNC's sample) and how many bad SPI replies the link had meanwhile (during a bad reply the
probe input is held, a trigger then counts late).

## How exact a probe point is

LinuxCNC sees the probe once per servo period (1 ms) and keeps the position of that moment. At
5 mm/s that is a **0.005 mm grid**, plus the jitter between the board reading the pin and the SPI
frame (a few ms: 0.005–0.020 mm). Two things make it better:

- **Two passes** (`[probe] second_speed`, default 1 mm/s): fast down to find the bed, back
  `second_retract`, then slowly — a fifth of the error. Used by every probing command.
- **The probe latch** (Remora firmware with the "Probe Latch" module, generated when the probe
  and Z's stepper are on the same board): the board reads the probe in its 40 kHz base thread and
  captures Z's step count at the trigger edge. Probing uses that height (exact to 25 µs, a fraction
  of a step) whenever it captured during the move and agrees with LinuxCNC's within 0.5 mm. What
  is left is the probe's own switching.

A shift between runs that the probing cannot explain (the board's step count is what the motor
was told) is mechanical or the probe itself: an inductive probe drifts with its temperature, a
motor can lose steps on the fast retract. Compare samples 1–10 with 91–100 of
`PROBE_ACCURACY SAMPLES=100`.

## PROBE_CALIBRATE — measuring z_offset

The paper test, as in Klipper:

1. Home, move the probe over the middle of the bed, run `PROBE_CALIBRATE`. It probes, lifts
   5 mm, moves the nozzle over the spot the probe touched and lowers it to the probe's trigger
   height. Bed mesh compensation is switched off for the test.
2. Lower the nozzle until a sheet of paper just drags: the Z jog buttons, or `TESTZ Z=-0.1`
   (`TESTZ Z=0.05` back up). Each `TESTZ` logs the `z_offset` that height gives.
3. `ACCEPT` saves the `z_offset` to `calibration.ini` ({doc}`calibration`): probing uses it at
   once; when Z homes on the probe, Z homing takes it at the next LinuxCNC start. `ABORT`
   stops without a value.

The **Calibration** tab's *Probe Z offset* card does the same with buttons.

### z_offset over the bed temperature (inductive probes)

An inductive probe triggers at a slightly different height when it and the bed are warm — a
few hundredths of a millimetre between a cold and a 60 °C bed, enough to spoil a first layer
when the bed is probed hot. Every `ACCEPT` also keeps the bed's temperature at that moment as
one point of a curve (`[CALIBRATION] PROBE_Z_OFFSET_TEMPS` in `calibration.ini`).

The **Calibration** tab's *Probe temperature curve* card runs it as one guided sequence:

**start → probe → heat → probe → heat → probe → finished**

* **Start** (the bed cold, at least 10 °C below the first temperature; Z homed; the nozzle over
  the bed's middle): the saved points are removed, the bed switched off, and the paper test
  begins at the cold bed — the step buttons and *Accept* on the same card.
* After each *Accept* the nozzle lifts 10 mm and the bed heats to the next temperature
  (*temp1*, default 45 °C, then *temp2*, 55 °C) and is held there *soak* minutes (default 3) so
  the probe warms up too. *Skip wait* ends the soak early.
* **Probe**: back to the start position, the next paper test.
* **Finished** after the third point: the bed goes off, the card shows the curve.

*Abort curve*, an E-stop or the machine switched off, a lost bed reading or a bed that does
not reach its temperature within 20 minutes end it with the bed off; the points taken stay.

By hand it is the same — the paper test at a few bed temperatures, e.g.:

1. cold bed (room temperature): `PROBE_CALIBRATE`, paper test, `ACCEPT`;
2. bed at 45 °C, **held for a few minutes** (the probe hangs above the bed and warms up more
   slowly than the bed): the same again;
3. bed at 55 °C (better: the temperature you print at): the same again.

From two points on, the bed mesh (`BED_MESH_CALIBRATE`, `G29`, the adaptive mesh) takes the
`z_offset` of the bed's temperature at the time: a straight line through two points, the
best-fitting parabola through three or more. Past the measured temperatures the curve goes on
straight; more than 15 °C past them the console warns — calibrate at that temperature too.
A test repeated within 3 °C of an earlier point replaces it. The console logs the offset each
mesh used.

* The bed's temperature is read from the heated bed's sensor; without one (or without a
  reading) the single `z_offset` is used.
* When Z homes on the probe, the homed Z is off by the same drift; a mesh probed at that
  temperature carries the difference, so mesh compensation corrects it.
* The first-layer calibration moves the whole curve by its correction. **Clear** on the card
  removes the curve with the `z_offset`.

## Z_TILT_ADJUST

Levels several Z motors: probes `[z_tilt] points`, fits a plane and moves each Z motor by its
correction, repeating up to `retries` times until within `retry_tolerance`. The measurements
go to the console under *Debug*, one summary under *Info*.

## BED_MESH_CALIBRATE

```text
BED_MESH_CALIBRATE [PROFILE=name]
```

Probes the `[bed_mesh]` grid, saves the mesh and switches Z compensation on. The **Calibration**
tab's *Bed mesh* card starts it; its *Details* show the meshes as heat maps.

`G29` runs `Z_TILT_ADJUST`, then `BED_MESH_CALIBRATE`. A program's start G-code `G29` runs the
same before the program. Klipper start G-code works too: `Z_TILT_ADJUST` and
`BED_MESH_CALIBRATE ADAPTIVE=1` in the start G-code run before the program, the mesh only over the
print's area plus `[bed_mesh] adaptive_margin` (a fresh, local mesh for every print). After a
`G29` a file's own `BED_MESH_CALIBRATE` is not run a second time.
