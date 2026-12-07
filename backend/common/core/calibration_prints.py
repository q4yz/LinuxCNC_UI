"""Calibration test prints, generated from the machine's profile as
Marlin-style G-code (the G-code converter turns it into the machine's
NGC like any slicer file: heating, homing, ``E`` -> A, ``M186``).

* :func:`skew_square` — a square frame for XY skew: measure the
  diagonals AC, BD and the side AD (A front left, B front right, C back
  right, D back left — a solid tab inside corner A marks it).
* :func:`pa_tower` — a single-wall square tower whose pressure advance
  grows with the height (``SET_PRESSURE_ADVANCE`` every band): the
  height where the corners look best gives ``start + factor * height``.

* :func:`all_in_one` — all of them on one plate (skew frame, first-layer
  patch, flow cube, pressure advance tower, retraction pillars), the
  pressure advance and the retraction ramped on their own object only.

And the results: :func:`skew_result`, :func:`pa_result`.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, List, Mapping, Optional, Tuple

from core.skew import skew_factor

#: Retraction for travel moves (mm / mm/s).
RETRACT = 0.8
RETRACT_SPEED = 35.0
TRAVEL_SPEED = 150.0
FIRST_LAYER_SPEED = 25.0
#: Free border around a test print on the bed (mm).
BED_MARGIN = 15.0


@dataclass
class PrintSettings:
    hotend: float
    bed: float
    nozzle: float = 0.4
    filament: float = 1.75
    x_min: float = 0.0
    x_max: float = 200.0
    y_min: float = 0.0
    y_max: float = 200.0
    z_max: float = 200.0
    #: ``[bed_mesh]`` and ``[probe]``: the start G-code probes the print's
    #: area (``BED_MESH_CALIBRATE ADAPTIVE=1``, on the hot bed).
    mesh: bool = False

    # @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
    @property
    def layer(self) -> float:
        """~75 % of the nozzle, as Klipper's tuning prints."""
        return round(0.75 * self.nozzle, 2)

    # @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
    @property
    def width(self) -> float:
        return round(1.125 * self.nozzle, 3)

    # @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
    @property
    def centre(self) -> Tuple[float, float]:
        return (self.x_min + self.x_max) / 2.0, (self.y_min + self.y_max) / 2.0

    # @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
    def largest(self, wanted: float) -> float:
        """``wanted`` mm, at most what fits the bed with a margin."""
        room = min(self.x_max - self.x_min, self.y_max - self.y_min) - 2 * BED_MARGIN
        if room < 20:
            raise ValueError(f"the bed ({self.x_max - self.x_min:g} × {self.y_max - self.y_min:g} mm) is too small")
        return min(float(wanted), room)


# @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
def settings_from_payload(payload: Mapping[str, Any], hotend: float, bed: float) -> PrintSettings:
    """The bed (X / Y travel), the nozzle and filament of the machine."""
    limits = {}
    for axis in payload.get("axes") or []:
        letter = str(axis.get("id", "")).lower()
        if letter in ("x", "y", "z") and axis.get("position_max") is not None:
            limits[letter] = (float(axis.get("position_min") or 0.0), float(axis["position_max"]))
    if "x" not in limits or "y" not in limits:
        raise ValueError("the profile has no X / Y travel (position_max)")
    extruder = next((t for t in payload.get("tools") or [] if isinstance(t, dict) and t.get("type") == "extruder"), {})
    return PrintSettings(
        hotend=float(hotend), bed=float(bed),
        nozzle=float(extruder.get("nozzle_diameter") or 0.4),
        filament=float(extruder.get("filament_diameter") or 1.75),
        x_min=limits["x"][0], x_max=limits["x"][1], y_min=limits["y"][0], y_max=limits["y"][1],
        z_max=limits.get("z", (0.0, 200.0))[1],
        mesh=isinstance(payload.get("bed_mesh"), dict) and isinstance(payload.get("probe"), dict)
        and bool(payload["probe"].get("pin")),
    )


@dataclass
class _Writer:
    s: PrintSettings
    lines: List[str] = field(default_factory=list)
    x: Optional[float] = None
    y: Optional[float] = None
    z: float = 0.0
    retracted: bool = False
    retract_length: float = RETRACT
    retract_speed: float = RETRACT_SPEED
    #: What the last retraction took back (the unretraction gives that back,
    #: even when ``retract_length`` changed in between).
    retracted_by: float = RETRACT
    #: Lines for just before the next extrusion — after the travel to it,
    #: before the unretraction (a pause there leaves no blob).
    queued: List[str] = field(default_factory=list)

    # @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
    def emit(self, line: str) -> None:
        self.lines.append(line)

    # @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
    def e_for(self, length: float, width: float, height: float) -> float:
        area = math.pi * (self.s.filament / 2.0) ** 2
        return length * width * height / area

    # @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
    def travel(self, x: float, y: float) -> None:
        if self.x is not None and math.hypot(x - self.x, y - (self.y or 0.0)) > 2.0 and not self.retracted:
            self.emit(f"G1 E-{self.retract_length:.3f} F{self.retract_speed * 60:g}")
            self.retracted, self.retracted_by = True, self.retract_length
        self.emit(f"G0 X{x:.3f} Y{y:.3f} F{TRAVEL_SPEED * 60:g}")
        self.x, self.y = x, y

    # @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
    def layer_z(self, z: float) -> None:
        self.z = z
        self.emit(f"G1 Z{z:.3f} F600")

    # @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
    def extrude(self, x: float, y: float, speed: float, width: Optional[float] = None) -> None:
        if self.queued:
            self.lines += self.queued
            self.queued = []
        if self.retracted:
            self.emit(f"G1 E{self.retracted_by:.3f} F{self.retract_speed * 60:g}")
            self.retracted = False
        assert self.x is not None and self.y is not None
        length = math.hypot(x - self.x, y - self.y)
        e = self.e_for(length, width or self.s.width, self.s.layer)
        self.emit(f"G1 X{x:.3f} Y{y:.3f} E{e:.5f} F{speed * 60:g}")
        self.x, self.y = x, y

    # @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
    def rectangle(self, x0: float, y0: float, x1: float, y1: float, speed: float) -> None:
        """A closed loop from (x0, y0), counter-clockwise."""
        self.travel(x0, y0)
        for x, y in ((x1, y0), (x1, y1), (x0, y1), (x0, y0)):
            self.extrude(x, y, speed)

    # @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
    def fill(self, x0: float, y0: float, x1: float, y1: float, speed: float, along_x: bool) -> None:
        """Zigzag lines, one width apart."""
        w = self.s.width
        if along_x:
            lines = max(1, int((y1 - y0) / w))
            for k in range(lines):
                y = y0 + w / 2 + k * w
                a, b = (x0, x1) if k % 2 == 0 else (x1, x0)
                if k == 0:
                    self.travel(a, y)
                else:
                    self.extrude(a, y, speed)
                self.extrude(b, y, speed)
        else:
            lines = max(1, int((x1 - x0) / w))
            for k in range(lines):
                x = x0 + w / 2 + k * w
                a, b = (y0, y1) if k % 2 == 0 else (y1, y0)
                if k == 0:
                    self.travel(x, a)
                else:
                    self.extrude(x, a, speed)
                self.extrude(x, b, speed)

    # @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
    def start(self, title: str) -> None:
        s = self.s
        self.lines += [
            f"; LinuxCNC_UI calibration print: {title}",
            f"; nozzle {s.nozzle:g} mm, filament {s.filament:g} mm, layer {s.layer:g} mm, width {s.width:g} mm",
            f"M140 S{s.bed:g}",
            f"M104 S{s.hotend:g}",
            "G28",
            f"M190 S{s.bed:g}",
            # the print's area on the hot bed (runs before the program, the
            # bed heated first): the first layer sticks wherever it lies
            *(["BED_MESH_CALIBRATE ADAPTIVE=1"] if s.mesh else []),
            f"M109 S{s.hotend:g}",
            "G90",
            "M83",
            "G1 Z5 F600",
        ]
        # purge line along the front
        x0 = s.x_min + BED_MARGIN / 2
        y0 = s.y_min + BED_MARGIN / 3
        self.travel(x0, y0)
        self.layer_z(s.layer)
        self.extrude(min(x0 + 80.0, s.x_max - BED_MARGIN / 2), y0, FIRST_LAYER_SPEED, width=s.width * 1.5)
        self.emit(f"G1 E-{self.retract_length:.3f} F{self.retract_speed * 60:g}")
        self.retracted, self.retracted_by = True, self.retract_length
        self.layer_z(s.layer + 0.6)

    # @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
    def end(self, extra: Optional[List[str]] = None) -> None:
        self.lines += [
            f"G1 E-{RETRACT * 2:g} F{RETRACT_SPEED * 60:g}",
            "G91",
            "G1 Z10 F600",
            "G90",
            *(extra or []),
            "M104 S0",
            "M140 S0",
            "M107",
            "G28 X",
            "M2",
        ]


# --------------------------------------------------------------------------- #
# Skew                                                                         #
# --------------------------------------------------------------------------- #

# @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
def skew_square(s: PrintSettings, size: float = 100.0, height: float = 3.0, perimeters: int = 4) -> str:
    """A square frame, outer corners A (front left) B C D counter-clockwise,
    a solid tab inside corner A."""
    size = s.largest(size)
    cx, cy = s.centre
    x0, y0, x1, y1 = cx - size / 2, cy - size / 2, cx + size / 2, cy + size / 2
    w = s.width
    layers = max(3, round(height / s.layer))
    tab = min(12.0, size / 6)
    out = _Writer(s)
    out.start(f"skew square {size:g} mm")
    for n in range(layers):
        out.emit(f"; layer {n + 1}/{layers}")
        if n == 1:
            out.emit("M106 S255")
        out.layer_z(s.layer * (n + 1))
        speed = FIRST_LAYER_SPEED if n == 0 else 40.0
        for k in range(perimeters):  # outer first: the outer size is what is measured
            inset = w / 2 + k * w
            out.rectangle(x0 + inset, y0 + inset, x1 - inset, y1 - inset, speed)
        inner = perimeters * w
        out.fill(x0 + inner, y0 + inner, x0 + inner + tab, y0 + inner + tab, speed, along_x=n % 2 == 0)
    out.end()
    return "\n".join(out.lines) + "\n"


# @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
def skew_result(ac: float, bd: float, ad: float, printed_with: float) -> float:
    """The new factor: the skew measured on a print that already had
    ``printed_with`` applied, plus that."""
    return printed_with + skew_factor(ac, bd, ad)


# --------------------------------------------------------------------------- #
# Pressure advance                                                             #
# --------------------------------------------------------------------------- #

# @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
def pa_value(start: float, factor: float, height: float) -> float:
    return start + factor * height


# @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
def pa_tower(s: PrintSettings, size: float = 60.0, height: float = 40.0, start: float = 0.0,
             factor: float = 0.005, speed: float = 100.0, band: float = 1.0, restore: float = 0.0) -> str:
    """A single-wall square tower; pressure advance ``start + factor * z``
    set every ``band`` mm; ``restore`` is set again at the end."""
    size = s.largest(size)
    cx, cy = s.centre
    x0, y0, x1, y1 = cx - size / 2, cy - size / 2, cx + size / 2, cy + size / 2
    layers = max(5, round(height / s.layer))
    out = _Writer(s)
    out.start(f"pressure advance tower: {start:g} + {factor:g} per mm")
    out.emit(f"SET_PRESSURE_ADVANCE ADVANCE={start:.4f}")
    current_band = 0
    for n in range(layers):
        z = s.layer * (n + 1)
        out.emit(f"; layer {n + 1}/{layers}")
        out.layer_z(z)
        if n == 0:
            # a brim: three loops outside the wall, slowly
            for k in range(3, 0, -1):
                d = k * s.width
                out.rectangle(x0 - d, y0 - d, x1 + d, y1 + d, FIRST_LAYER_SPEED)
            out.rectangle(x0, y0, x1, y1, FIRST_LAYER_SPEED)
            continue
        if n == 1:
            out.emit("M106 S255")
        b = int(z // band)
        if b != current_band:
            current_band = b
            out.emit(f"SET_PRESSURE_ADVANCE ADVANCE={pa_value(start, factor, b * band):.4f}")
        out.rectangle(x0, y0, x1, y1, speed)
    out.end([f"SET_PRESSURE_ADVANCE ADVANCE={restore:.4f}"])
    return "\n".join(out.lines) + "\n"


# @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
def pa_result(start: float, factor: float, height: float) -> float:
    if height < 0:
        raise ValueError("the height cannot be negative")
    return round(pa_value(start, factor, height), 4)


# --------------------------------------------------------------------------- #
# Extruder steps (rotation_distance)                                           #
# --------------------------------------------------------------------------- #

# @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
def extrude_test(s: PrintSettings, length: float = 100.0, speed: float = 1.0) -> str:
    """Heat, lift the nozzle clear of the bed and extrude ``length`` mm
    slowly (no slipping); mark the filament 120 mm above the extruder first."""
    lift = max(5.0, min(50.0, s.z_max - 10.0))
    return "\n".join([
        f"; LinuxCNC_UI calibration: extrude {length:g} mm at {speed:g} mm/s",
        "G28",
        "G90",
        f"G1 Z{lift:g} F600",
        f"M109 S{s.hotend:g}",
        "M83",
        f"G1 E{length:g} F{speed * 60:g}",
        "M104 S0",
        "M2",
    ]) + "\n"


# @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
def steps_result(scale: float, requested: float, extruded: float) -> float:
    """``[JOINT_n] SCALE`` (steps per mm) that feeds ``requested`` when the
    old one fed ``extruded``."""
    if extruded <= 0 or requested <= 0:
        raise ValueError("the lengths must be positive")
    return scale * requested / extruded


# --------------------------------------------------------------------------- #
# Flow                                                                         #
# --------------------------------------------------------------------------- #

# @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
def flow_cube(s: PrintSettings, size: float = 30.0, height: float = 10.0, speed: float = 40.0) -> str:
    """A single-wall cube (a brim on the first layer): its wall should be
    ``s.width`` thick."""
    size = s.largest(size)
    cx, cy = s.centre
    x0, y0, x1, y1 = cx - size / 2, cy - size / 2, cx + size / 2, cy + size / 2
    layers = max(5, round(height / s.layer))
    out = _Writer(s)
    out.start(f"flow cube {size:g} mm, wall {s.width:g} mm")
    for n in range(layers):
        out.emit(f"; layer {n + 1}/{layers}")
        out.layer_z(s.layer * (n + 1))
        if n == 0:
            for k in range(4, 0, -1):
                d = k * s.width
                out.rectangle(x0 - d, y0 - d, x1 + d, y1 + d, FIRST_LAYER_SPEED)
            out.rectangle(x0, y0, x1, y1, FIRST_LAYER_SPEED)
            continue
        if n == 1:
            out.emit("M106 S255")
        out.rectangle(x0, y0, x1, y1, speed)
    out.end()
    return "\n".join(out.lines) + "\n"


# @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
def flow_result(flow_used: float, expected: float, measured: float) -> float:
    """The flow (%) that gives ``expected`` where ``flow_used`` gave ``measured``."""
    if measured <= 0:
        raise ValueError("the wall cannot be 0 mm")
    return round(flow_used * expected / measured, 1)


# --------------------------------------------------------------------------- #
# First layer                                                                  #
# --------------------------------------------------------------------------- #

# @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
def first_layer_patches(s: PrintSettings, size: float = 25.0) -> str:
    """One layer: a square patch in the middle (tune the live Z offset on it)
    and one near each corner (the bed mesh's / tilt's check)."""
    size = min(float(size), (min(s.x_max - s.x_min, s.y_max - s.y_min) - 3 * BED_MARGIN) / 3)
    cx, cy = s.centre
    dx = (s.x_max - s.x_min) / 2 - BED_MARGIN - size / 2
    dy = (s.y_max - s.y_min) / 2 - BED_MARGIN - size / 2
    centres = [(cx, cy), (cx - dx, cy - dy), (cx + dx, cy - dy), (cx + dx, cy + dy), (cx - dx, cy + dy)]
    out = _Writer(s)
    out.start(f"first layer: {len(centres)} patches of {size:g} mm")
    out.layer_z(s.layer)
    for k, (px, py) in enumerate(centres):
        out.emit(f"; patch {k + 1}/{len(centres)}" + (" (middle: tune the live Z offset here)" if k == 0 else ""))
        x0, y0, x1, y1 = px - size / 2, py - size / 2, px + size / 2, py + size / 2
        out.rectangle(x0, y0, x1, y1, FIRST_LAYER_SPEED)
        w = s.width
        out.fill(x0 + w, y0 + w, x1 - w, y1 - w, FIRST_LAYER_SPEED, along_x=True)
    out.end()
    return "\n".join(out.lines) + "\n"


# @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
def first_layer_result(current: float, live_offset: float) -> float:
    """The probe's ``z_offset`` / Z's ``HOME_OFFSET`` with the live Z
    offset in it: the nozzle had to go ``live_offset`` up (+) — the
    nozzle at the trigger, the switch, is that much lower."""
    return round(current - live_offset, 4)


# --------------------------------------------------------------------------- #
# Retraction                                                                   #
# --------------------------------------------------------------------------- #

# @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
def retraction_tower(s: PrintSettings, start: float = 0.0, factor: float = 0.05, height: float = 30.0,
                     speed: float = 35.0, band: float = 1.0, gap: float = 40.0) -> str:
    """Two small towers ``gap`` mm apart; every layer travels between them
    with a retraction of ``start + factor * z`` (stepped every ``band`` mm)
    at ``speed`` mm/s: the stringing between them stops at a height."""
    side = 10.0
    cx, cy = s.centre
    gap = min(gap, s.largest(gap + side) - side)
    towers = [(cx - gap / 2, cy), (cx + gap / 2, cy)]
    layers = max(5, round(height / s.layer))
    out = _Writer(s)
    out.start(f"retraction tower: {start:g} + {factor:g} mm per mm at {speed:g} mm/s")
    out.retract_speed = speed
    for n in range(layers):
        z = s.layer * (n + 1)
        out.retract_length = max(0.0, start + factor * (int(z // band) * band)) if n else RETRACT
        out.emit(f"; layer {n + 1}/{layers}, retraction {out.retract_length:.2f} mm")
        if n == 1:
            out.emit("M106 S255")
        out.layer_z(z)
        order = towers if n % 2 == 0 else towers[::-1]
        for tx, ty in order:
            x0, y0, x1, y1 = tx - side / 2, ty - side / 2, tx + side / 2, ty + side / 2
            for k in range(3):
                inset = s.width / 2 + k * s.width
                out.rectangle(x0 + inset, y0 + inset, x1 - inset, y1 - inset,
                              FIRST_LAYER_SPEED if n == 0 else 40.0)
    out.end()
    return "\n".join(out.lines) + "\n"


# @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
def retraction_result(start: float, factor: float, height: float) -> float:
    if height < 0:
        raise ValueError("the height cannot be negative")
    return round(start + factor * height, 2)


# --------------------------------------------------------------------------- #
# All in one                                                                   #
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class AllInOneLayout:
    """Where the parts of :func:`all_in_one` are (centres, sizes in mm)."""
    frame: float
    pa_centre: Tuple[float, float]
    pa_size: float
    cube_centre: Tuple[float, float]
    cube_size: float
    pillars: Tuple[Tuple[float, float], Tuple[float, float]]
    pillar_size: float
    patch_centre: Tuple[float, float]
    patch_size: float

    # @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
    @classmethod
    def for_settings(cls, s: PrintSettings, size: float) -> AllInOneLayout:
        f = s.largest(size)
        if f < 60:
            raise ValueError(f"the bed has room for a {f:g} mm frame — the all-in-one print needs 60 mm")
        cx, cy = s.centre
        q = f / 4
        return cls(
            frame=f,
            pa_centre=(cx - q, cy + q), pa_size=round(min(0.36 * f, f / 2 - 12), 1),  # back left
            cube_centre=(cx + q, cy + q), cube_size=round(0.25 * f, 1),  # back right
            pillars=((cx - q - f / 8, cy - q + 3), (cx - q + f / 8, cy - q + 3)), pillar_size=round(0.08 * f, 1),
            patch_centre=(cx + q, cy - q), patch_size=round(0.2 * f, 1),  # front right
        )


# @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
def all_in_one(s: PrintSettings, size: float = 100.0, height: float = 30.0, *, pa_start: float = 0.0,
               pa_factor: float = 0.005, pa_fixed: float = 0.0, pa_speed: float = 100.0,
               retract_start: float = 0.0, retract_factor: float = 0.05, retract_speed: float = 35.0,
               band: float = 1.0, frame_height: float = 3.0, cube_height: float = 10.0,
               perimeters: int = 4) -> str:
    """One plate for skew, first layer, flow, pressure advance and retraction:

    * the skew frame (:func:`skew_square`, corners A B C D, the tab in A)
      around everything, ``frame_height`` tall;
    * a first-layer patch (front right): tune the live Z offset on it;
    * a single-wall flow cube (back right), ``cube_height`` tall;
    * a single-wall pressure advance tower (back left): pressure advance
      ``pa_start + pa_factor · z`` **on the tower only**;
    * two retraction pillars (front left): the travel between them
      retracts ``retract_start + retract_factor · z`` at ``retract_speed``,
      every other travel the normal :data:`RETRACT`.

    Every other part prints at ``pa_fixed`` (the K in use): the pressure
    advance switches (``SET_PRESSURE_ADVANCE`` -> ``M186``, synchronised
    with the moves) before and after the tower on each layer.
    """
    lay = AllInOneLayout.for_settings(s, size)
    cx, cy = s.centre
    f, w = lay.frame, s.width
    x0, y0, x1, y1 = cx - f / 2, cy - f / 2, cx + f / 2, cy + f / 2
    tower_layers = max(5, round(height / s.layer))
    frame_layers = max(3, round(frame_height / s.layer))
    cube_layers = max(5, round(min(cube_height, height) / s.layer))
    tab = min(12.0, f / 6)
    out = _Writer(s)
    out.start(f"all in one {f:g} mm: skew, first layer, flow, pressure advance {pa_start:g} + {pa_factor:g}/mm, "
              f"retraction {retract_start:g} + {retract_factor:g} mm/mm at {retract_speed:g} mm/s")
    pa_now = pa_fixed
    out.emit(f"SET_PRESSURE_ADVANCE ADVANCE={pa_fixed:.4f}")

    # @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
    def set_pa(value: float) -> None:
        nonlocal pa_now
        # with the next extrusion: the nozzle has left the part it printed
        # and is retracted while LinuxCNC stops for the M-code
        if abs(value - pa_now) > 1e-6:
            out.queued = [line for line in out.queued if not line.startswith("SET_PRESSURE_ADVANCE")]
            out.queued.append(f"SET_PRESSURE_ADVANCE ADVANCE={value:.4f}")
            pa_now = value

    # @intent:INT-0035 Calibration prints are generated as Marlin G-code and go through the normal converter
    def square(centre: Tuple[float, float], side: float) -> Tuple[float, float, float, float]:
        return centre[0] - side / 2, centre[1] - side / 2, centre[0] + side / 2, centre[1] + side / 2

    for n in range(tower_layers):
        z = s.layer * (n + 1)
        first = n == 0
        speed = FIRST_LAYER_SPEED if first else 40.0
        out.emit(f"; layer {n + 1}/{tower_layers}")
        if n == 1:
            out.emit("M106 S255")
        out.layer_z(z)
        set_pa(pa_fixed)
        if n < frame_layers:
            out.emit("; skew frame")
            for k in range(perimeters):  # outer first: its outer size is measured
                inset = w / 2 + k * w
                out.rectangle(x0 + inset, y0 + inset, x1 - inset, y1 - inset, speed)
            inner = perimeters * w
            out.fill(x0 + inner, y0 + inner, x0 + inner + tab, y0 + inner + tab, speed, along_x=n % 2 == 0)
        if first:
            out.emit("; first layer patch: tune the live Z offset here")
            px0, py0, px1, py1 = square(lay.patch_centre, lay.patch_size)
            out.rectangle(px0, py0, px1, py1, FIRST_LAYER_SPEED)
            out.fill(px0 + w, py0 + w, px1 - w, py1 - w, FIRST_LAYER_SPEED, along_x=True)
        if n < cube_layers:
            out.emit("; flow cube")
            cx0, cy0, cx1, cy1 = square(lay.cube_centre, lay.cube_size)
            if first:
                for k in range(4, 0, -1):
                    d = k * w
                    out.rectangle(cx0 - d, cy0 - d, cx1 + d, cy1 + d, FIRST_LAYER_SPEED)
            out.rectangle(cx0, cy0, cx1, cy1, speed)
        # the retraction pillars: the ramp on the travel between them only
        ramp = RETRACT if first else max(0.0, retract_start + retract_factor * (int(z // band) * band))
        out.emit(f"; retraction pillars, {ramp:.2f} mm between them")
        order = lay.pillars if n % 2 == 0 else lay.pillars[::-1]
        for k, centre in enumerate(order):
            if k == 1:
                out.retract_length, out.retract_speed = ramp, (RETRACT_SPEED if first else retract_speed)
            qx0, qy0, qx1, qy1 = square(centre, lay.pillar_size)
            for loop in range(3):
                inset = w / 2 + loop * w
                out.rectangle(qx0 + inset, qy0 + inset, qx1 - inset, qy1 - inset, speed)
                if k == 1 and loop == 0:
                    out.retract_length, out.retract_speed = RETRACT, RETRACT_SPEED
        # the pressure advance tower: its own K
        tx0, ty0, tx1, ty1 = square(lay.pa_centre, lay.pa_size)
        if first:
            out.emit("; pressure advance tower (brim)")
            for k in range(3, 0, -1):
                d = k * w
                out.rectangle(tx0 - d, ty0 - d, tx1 + d, ty1 + d, FIRST_LAYER_SPEED)
            out.rectangle(tx0, ty0, tx1, ty1, FIRST_LAYER_SPEED)
            continue
        out.emit("; pressure advance tower")
        set_pa(pa_value(pa_start, pa_factor, int(z // band) * band))
        out.rectangle(tx0, ty0, tx1, ty1, pa_speed)
    out.end([f"SET_PRESSURE_ADVANCE ADVANCE={pa_fixed:.4f}"])
    return "\n".join(out.lines) + "\n"


__all__ = ["AllInOneLayout", "PrintSettings", "all_in_one", "extrude_test", "retraction_result", "retraction_tower", "first_layer_patches", "first_layer_result", "flow_cube", "flow_result",
           "steps_result", "pa_result", "pa_tower", "pa_value", "settings_from_payload", "skew_result",
           "skew_square"]
