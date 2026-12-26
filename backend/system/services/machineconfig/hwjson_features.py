"""Feature, calibration, homing, probe, LED, and IO payload builders for ``hardware.json`` v2."""

from __future__ import annotations

from typing import Any

from core import motion_io
from core.homing_routine import homed_axes, parse_homing_routine
from core.z_tilt import collinear
from models.machineconfig import AdaptivePurge, Extruder, FilamentChange, MachineConfigGraph

from .parser.errors import InvalidValueError
from .parser.naming import derive_axis_letter


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _estop_payload(estop) -> dict[str, Any]:
    """Build the top-level ``estop`` object.

    Both fields stay ``None`` for an empty ``[estop]`` block — a
    valid, singleton object (not an absent key), matching the "an
    empty [estop] block is valid" requirement (`.agent/component/
    estop.md`).
    """
    return {
        "fault_pin": estop.fault_pin,
        "out_pin": estop.out_pin,
    }


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _output_pin_payload(output_pin) -> dict[str, Any]:
    return {
        "id": output_pin.name,
        "pin": output_pin.pin,
        "pwm": output_pin.pwm,
        "value": output_pin.value,
        "shutdown_value": output_pin.shutdown_value,
        "cycle_time": output_pin.cycle_time,
        "scale": output_pin.scale,
    }


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _input_pin_payload(input_pin) -> dict[str, Any]:
    return {
        "id": input_pin.name,
        "pin": input_pin.pin,
        "rising_ngc": input_pin.rising_ngc,
        "falling_ngc": input_pin.falling_ngc,
        "rising_halpin_set": [{"output": o, "value": v} for o, v in input_pin.rising_halpin_set],
        "falling_halpin_set": [{"output": o, "value": v} for o, v in input_pin.falling_halpin_set],
    }


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _homing_override_payload(
    override, axis_ids: list[str], stepper_axes: list[str]
) -> dict[str, Any] | None:
    """The top-level ``homing_override`` object, or ``None`` without one.

    Checked against the machine's axes: ``axes`` defaults to every axis
    with a ``[stepper_*]``, every ``G28`` names an axis of the machine,
    and the routine homes every axis in ``axes`` — otherwise a home
    button would leave the machine unhomed. ``home_in_place`` are the
    remaining axes (an extruder: no switch, ``HOME_SEARCH_VEL = 0``) the
    routine does not home itself; the runner homes them at the end, so
    LinuxCNC sees every joint homed without a ``G28 A`` in the routine.
    """
    if override is None:
        return None
    known = "".join(axis_ids)
    axes = override.axes or "".join(a for a in axis_ids if a in stepper_axes)
    unknown = [a for a in axes if a not in axis_ids]
    if unknown:
        raise InvalidValueError(
            "homing_override", "axes", axes, f"axes of this machine ({known}); {''.join(unknown)} is none"
        )
    steps = parse_homing_routine(override.gcode)
    for step in steps:
        if any(a.lower() not in axis_ids for a in step.axes):
            raise InvalidValueError("homing_override", "gcode", step.line, f"a G28 of this machine's axes ({known})")
    homed = homed_axes(steps)
    if homed is not None:
        skipped = [a for a in axes if a.upper() not in homed]
        if skipped:
            raise InvalidValueError(
                "homing_override", "gcode", "(the routine)",
                f"a G28 for every axis in 'axes' ({axes}) — {''.join(skipped)} is never homed",
            )
    in_place = [a for a in axis_ids if a not in stepper_axes and (homed is not None and a.upper() not in homed)]
    return {"gcode": override.gcode, "axes": axes, "home_in_place": in_place}


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _z_tilt_payload(graph: MachineConfigGraph, axes_records: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The top-level ``z_tilt`` object, or ``None`` without ``[z_tilt]``.

    One pivot per Z motor (joint, in ``[stepper_z]``, ``[stepper_z1]``
    order), a ``[probe]`` to probe with, and points that span a plane
    when the pivots do. ``probe_min_z`` (``[stepper_z] position_min``)
    is how far down a probe move may search.
    """
    z_tilt = graph.z_tilt
    if z_tilt is None:
        return None
    if graph.probe is None or not graph.probe.pin:
        raise InvalidValueError("z_tilt", "points", "(probing)", "a [probe] section with a pin to probe with")
    z_axis = next((a for a in axes_records if a.get("id") == "z"), None)
    joints = [int(j) for j in (z_axis or {}).get("joint_numbers") or []]
    if len(joints) < 2:
        raise InvalidValueError(
            "z_tilt", "z_positions", f"{len(z_tilt.z_positions)} position(s)",
            "a Z axis with two or more motors ([stepper_z], [stepper_z1], ...)",
        )
    if len(z_tilt.z_positions) != len(joints):
        raise InvalidValueError(
            "z_tilt", "z_positions", f"{len(z_tilt.z_positions)} position(s)",
            f"one per Z motor ({len(joints)})",
        )
    if not collinear(z_tilt.z_positions) and collinear(z_tilt.points):
        raise InvalidValueError(
            "z_tilt", "points", "(all on one line)",
            "at least three points not on one line — the motors span a plane",
        )
    stepper_z = graph.steppers.get("z")
    probe_min_z = float(getattr(stepper_z, "position_min", None) or 0.0)
    return {
        "z_positions": [list(p) for p in z_tilt.z_positions],
        "points": [list(p) for p in z_tilt.points],
        "joints": joints,
        "speed": z_tilt.speed,
        "horizontal_move_z": z_tilt.horizontal_move_z,
        "probe_speed": z_tilt.probe_speed,
        "probe_min_z": probe_min_z,
        "retries": z_tilt.retries,
        "retry_tolerance": z_tilt.retry_tolerance,
        "max_adjust": z_tilt.max_adjust,
    }


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _safe_z_home_payload(graph: MachineConfigGraph) -> dict[str, Any] | None:
    """Where X / Y go before Z homes, or ``None`` (Z homes where it stands).

    ``[safe_z_home] home_xy_position`` (the nozzle). Without it, a Z that
    homes on the probe (``probe:z_virtual_endstop``) gets the bed centre
    with the probe over it (centre - the probe offset): otherwise the first
    home touched down wherever X / Y homed, the corner, and later ones
    elsewhere. A Z switch without the section is left alone (it does not
    care where X / Y are)."""
    home = graph.safe_z_home
    if home is not None:
        x, y = home.home_xy_position
        return {"x": x, "y": y, "speed": home.speed, "z_hop": home.z_hop, "z_hop_speed": home.z_hop_speed}
    if not graph.z_virtual_endstop:
        return None

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    def centre(letter: str) -> float:
        stepper = graph.steppers.get(letter)
        low = float(getattr(stepper, "position_min", None) or 0.0)
        high = getattr(stepper, "position_max", None)
        return (low + (float(high) if high is not None else 200.0)) / 2.0

    probe = graph.probe
    return {
        "x": round(centre("x") - float(getattr(probe, "x_offset", 0.0) or 0.0), 3),
        "y": round(centre("y") - float(getattr(probe, "y_offset", 0.0) or 0.0), 3),
        "speed": 50.0, "z_hop": 0.0, "z_hop_speed": 15.0,
    }


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _z_virtual_endstop_payload(graph: MachineConfigGraph) -> dict[str, Any] | None:
    """How Z homes on the probe (``probe:z_virtual_endstop``), or ``None``:
    a probe move down over ``distance`` at ``speed`` (``[stepper_z]
    homing_speed``), back ``retract`` (``homing_retract_dist``), again at
    ``second_speed`` (``second_homing_speed``) — mm, mm/s, Klipper's
    defaults — then Z is homed where it stands (``position_endstop``)."""
    if not graph.z_virtual_endstop:
        return None
    z = graph.steppers.get("z")
    speed = float(getattr(z, "homing_speed", None) or 5.0)
    low = float(getattr(z, "position_min", None) or 0.0)
    high = float(getattr(z, "position_max", None) or 0.0)
    return {
        "speed": speed,
        "second_speed": float(getattr(z, "second_homing_speed", None) or speed / 2.0),
        "retract": float(getattr(z, "homing_retract_dist", None) if getattr(z, "homing_retract_dist", None) is not None else 5.0),
        "distance": max(high - low, 0.0) + 5.0,
    }


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _has_extruder(graph: MachineConfigGraph) -> bool:
    return any(isinstance(h, Extruder) for h in graph.heaters.values())


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _input_shaper_payload(graph: MachineConfigGraph) -> dict[str, Any] | None:
    shaper = graph.input_shaper
    if shaper is None:
        return None
    return {
        "freq_x": shaper.freq_x, "freq_y": shaper.freq_y,
        "type_x": shaper.type_x, "type_y": shaper.type_y,
        "damping_x": shaper.damping_x, "damping_y": shaper.damping_y,
    }


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _adxl345_payload(graph: MachineConfigGraph) -> dict[str, Any] | None:
    adxl = graph.adxl345
    if adxl is None:
        return None
    return {
        "spi_device": adxl.spi_device, "spi_speed": adxl.spi_speed, "axes_map": adxl.axes_map, "rate": adxl.rate,
        "accel_per_hz": adxl.accel_per_hz, "min_freq": adxl.min_freq, "max_freq": adxl.max_freq,
        "hz_per_sec": adxl.hz_per_sec,
        # a CAN node's accelerometer (Adxl345HalMapper); None: the host's spidev
        "cs_pin": adxl.cs_pin, "sclk_pin": adxl.sclk_pin, "mosi_pin": adxl.mosi_pin, "miso_pin": adxl.miso_pin,
    }


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _firmware_retraction_payload(graph: MachineConfigGraph) -> dict[str, Any] | None:
    """``[firmware_retraction]`` for the G-code converter (bare G10 / G11)."""
    retraction = graph.firmware_retraction
    if retraction is None:
        return None
    return {
        "retract_length": retraction.retract_length,
        "retract_speed": retraction.retract_speed,
        "unretract_extra_length": retraction.unretract_extra_length,
        "unretract_speed": retraction.unretract_speed,
    }


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _adaptive_purge_payload(graph: MachineConfigGraph) -> dict[str, Any] | None:
    """What a file's ``LINE_PURGE`` becomes (the G-code converter): every
    machine with an extruder, ``[adaptive_purge]`` or the defaults."""
    if not _has_extruder(graph):
        return None
    purge = graph.adaptive_purge or AdaptivePurge()
    return {
        "purge_height": purge.purge_height, "tip_distance": purge.tip_distance,
        "purge_margin": purge.purge_margin, "purge_amount": purge.purge_amount, "flow_rate": purge.flow_rate,
    }


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _filament_change_payload(graph: MachineConfigGraph) -> dict[str, Any] | None:
    """What ``M600`` does (``m600.ngc`` reads it from the INI): every
    machine with an extruder, ``[filament_change]`` or the defaults; the
    park position defaults to the X / Y minimum."""
    if not _has_extruder(graph):
        return None

    change = graph.filament_change or FilamentChange()

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    def low(letter: str) -> float:
        return float(getattr(graph.steppers.get(letter), "position_min", None) or 0.0)

    return {
        "park_x": change.park_x if change.park_x is not None else low("x"),
        "park_y": change.park_y if change.park_y is not None else low("y"),
        "z_lift": change.z_lift,
        "unload_length": change.unload_length,
        "unload_speed": change.unload_speed,
        "load_length": change.load_length,
        "load_speed": change.load_speed,
        "purge_length": change.purge_length,
        "purge_speed": change.purge_speed,
    }


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _ams_payload(graph: MachineConfigGraph) -> dict[str, Any] | None:
    """The AMS (``[ams]``): the backend's values and the tool change's
    (``ams_change.ngc`` via the INI). The park spot defaults to the X / Y
    minimum, ``unload_length`` to ``bowden_length`` + 50."""
    ams = graph.ams
    if ams is None:
        return None

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    def low(letter: str) -> float:
        return float(getattr(graph.steppers.get(letter), "position_min", None) or 0.0)

    cutter = ams.cutter_start_x is not None
    return {
        "toolhead_sensor": ams.toolhead_sensor,
        "hub_sensor": ams.hub_sensor,
        "bowden_length": ams.bowden_length,
        "feed_speed": ams.feed_speed,
        "retract_speed": ams.retract_speed,
        "approach_length": ams.approach_length,
        "approach_speed": ams.approach_speed,
        "unload_length": ams.unload_length if ams.unload_length is not None else ams.bowden_length + 50.0,
        "timeout": ams.timeout,
        "park_x": ams.park_x if ams.park_x is not None else low("x"),
        "park_y": ams.park_y if ams.park_y is not None else low("y"),
        "z_lift": ams.z_lift,
        "cutter": cutter,
        "cutter_start_x": ams.cutter_start_x or 0.0,
        "cutter_start_y": ams.cutter_start_y or 0.0,
        "cutter_end_x": ams.cutter_end_x or 0.0,
        "cutter_end_y": ams.cutter_end_y or 0.0,
        "cutter_speed": ams.cutter_speed,
        "cut_retract": ams.cut_retract,
        "sensor_to_nozzle": ams.sensor_to_nozzle,
        "load_speed": ams.load_speed,
        "purge_length": ams.purge_length,
        "purge_speed": ams.purge_speed,
        "accel": ams.accel,
        "enable_output": ams.enable_output,
        "buffer": ams.buffer,
        "buffer_neutral": ams.buffer_neutral,
        "buffer_tension": ams.buffer_tension,
        "buffer_speed": ams.buffer_speed,
        "buffer_limit": ams.buffer_limit,
        "feed_source": ams.feed_source,
        "feed_ratio": ams.feed_ratio,
        "slots": [
            {
                "index": slot.index,
                "step_pin": slot.step_pin,
                "dir_pin": slot.dir_pin,
                "enable_pin": slot.enable_pin,
                "sensor_pin": slot.sensor_pin,
                "steps_per_mm": round(slot.steps_per_mm, 6),
            }
            for slot in ams.slots
        ],
    }


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _bed_mesh_payload(bed_mesh, graph: MachineConfigGraph | None = None) -> dict[str, Any] | None:
    """The top-level ``bed_mesh`` object, or ``None`` without ``[bed_mesh]``.
    ``mesh_min`` / ``mesh_max`` default to the X / Y travel;
    ``probe_min_z`` is ``[stepper_z] position_min``."""
    if bed_mesh is None:
        return None
    steppers = graph.steppers if graph is not None else {}

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    def travel(letter: str) -> tuple[float, float]:
        stepper = steppers.get(letter)
        low = float(getattr(stepper, "position_min", None) or 0.0)
        high = getattr(stepper, "position_max", None)
        return low, float(high) if high is not None else 200.0

    (x_lo, x_hi), (y_lo, y_hi) = travel("x"), travel("y")
    mesh_min = list(bed_mesh.mesh_min) if bed_mesh.mesh_min else [x_lo, y_lo]
    mesh_max = list(bed_mesh.mesh_max) if bed_mesh.mesh_max else [x_hi, y_hi]
    return {
        "probe_count": list(bed_mesh.probe_count),
        "mesh_min": mesh_min,
        "mesh_max": mesh_max,
        "speed": bed_mesh.speed,
        "horizontal_move_z": bed_mesh.horizontal_move_z,
        "probe_speed": bed_mesh.probe_speed,
        "probe_min_z": float(getattr(steppers.get("z"), "position_min", None) or 0.0),
        "zero_reference_position": list(bed_mesh.zero_reference_position) if bed_mesh.zero_reference_position else None,
        "adaptive_margin": bed_mesh.adaptive_margin,
        "adaptive": bed_mesh.adaptive,
    }


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _probe_payload(probe) -> dict[str, Any] | None:
    """Build the top-level ``probe`` object, or ``None`` when the
    machine declared no ``[probe]`` section at all — unlike
    :func:`_estop_payload`, absence is the normal case here, not
    something ``build_hardware_json`` enforces against."""
    if probe is None:
        return None
    # The offsets only when set: a bare [probe] stays the empty object.
    return {
        "pin": probe.pin,
        "x_offset": probe.x_offset or None,
        "y_offset": probe.y_offset or None,
        "z_offset": probe.z_offset,
        # two-pass probing, only when set (the backend has defaults)
        **({"second_speed": probe.second_speed} if probe.second_speed is not None else {}),
        **({"second_retract": probe.second_retract} if probe.second_retract is not None else {}),
    }


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _tool_length_sensor_payload(sensor) -> dict[str, Any] | None:
    """The top-level ``tool_length_sensor`` object, or ``None`` when the
    machine declared no ``[tool_length_sensor]`` section."""
    if sensor is None:
        return None
    return {"pin": sensor.pin}


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _leds_payload(graph: MachineConfigGraph) -> list[dict[str, Any]]:
    return [
        {
            "id": led.name, "pin": led.pin, "chain_count": led.chain_count,
            "color_order": led.color_order, "segments": [list(s) for s in led.segments],
            "initial": list(led.initial),
        }
        for led in graph.neopixels.values()
    ]


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def build_feature_fields(
    graph: MachineConfigGraph,
    axes_records: list[dict[str, Any]],
) -> dict[str, Any]:
    """Return the 18 feature/IO top-level keys in exact v2 payload order."""
    return {
        "estop": _estop_payload(graph.estop),
        "probe": _probe_payload(graph.probe),
        "bed_mesh": _bed_mesh_payload(graph.bed_mesh, graph),
        "firmware_retraction": _firmware_retraction_payload(graph),
        "input_shaper": _input_shaper_payload(graph),
        "skew_correction": ({"xy_factor": graph.skew_xy_factor} if graph.skew_xy_factor is not None else None),
        "adxl345": _adxl345_payload(graph),
        "filament_change": _filament_change_payload(graph),
        "adaptive_purge": _adaptive_purge_payload(graph),
        "ams": _ams_payload(graph),
        "z_tilt": _z_tilt_payload(graph, axes_records),
        "z_virtual_endstop": _z_virtual_endstop_payload(graph),
        "safe_z_home": _safe_z_home_payload(graph),
        "leds": _leds_payload(graph),
        "homing_override": _homing_override_payload(
            graph.homing_override,
            [str(a["id"]) for a in axes_records],
            sorted({derive_axis_letter(name).lower() for name in graph.steppers}),
        ),
        "output_pins": [_output_pin_payload(p) for p in graph.output_pins.values()],
        "input_pins": [_input_pin_payload(p) for p in graph.input_pins.values()],
        "io_steppers": [
            {
                "id": m.name,
                "motor_id": motion_io.IO_STEPPER_FIRST_MOTOR + index,
                "step_pin": m.step_pin,
                "dir_pin": m.dir_pin,
                "enable_pin": m.enable_pin,
                "steps_per_unit": m.steps_per_unit,
                "accel": m.accel,
                "stop_sensor": m.stop_sensor,
            }
            for index, m in enumerate(graph.io_steppers.values())
        ],
        "analog_inputs": [
            {
                "id": p.name,
                "pin": p.pin,
                "scale": p.scale,
                "offset": p.offset,
                "update_hz": p.update_hz,
            }
            for p in graph.analog_inputs.values()
        ],
        "tool_length_sensor": _tool_length_sensor_payload(graph.tool_length_sensor),
    }
