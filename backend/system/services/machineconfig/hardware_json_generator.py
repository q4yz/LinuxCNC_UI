"""Generate ``hardware.json`` — the backend's high-level hardware overview.

``hardware.json`` is the canonical record of every pin, stepper,
driver, tool, sensor, endstop, and fan the backend knows about.
It is derived from the parsed Klipper graph at compile time and
consumed by everything that needs to query the hardware
(deployment tools, the console, future Remora firmware flasher)
without parsing the raw config again.

Shape
-----
The payload is the ``hardware.json`` v2 model — see
:mod:`backend.models.machineconfig.HardwareJsonModels`.
The model is flat with explicit ``id`` fields and string
references; the cross-reference validator walks the graph in one
pass to enforce every reference resolves into the right list.

Axes carry a string ``id`` (the canonical LinuxCNC letter —
``x``, ``y``, ``z``, ``a``, ...) and a ``joint_numbers: list[int]``
listing every driving joint's integer ``joint_number``. Joints
(physical motors) keep their own string ``id`` and integer
``joint_number`` so the runtime can map a wire ``joint_number``
to a Remora stepgen channel ``remora.joint.{N}.*``.

IDs are auto-assigned from the Klipper section name. ``[stepper_x]``
becomes ``id: "stepper_x"``; ``[heater_bed]`` becomes
``id: "heater_bed"``. The same convention applies to switches —
``[endstop_switch X_MIN]`` (or an inline ``endstop_pin:`` on
``[stepper_x]``) becomes a single ``Endstop`` record with id
``"endstop_x_min"`` carrying only ``{id, pin}``. Each axis hosts
the switch via a single ``endstop: "endstop_x_min"`` reference (the
primary/first joint's switch, kept for backward compatibility); one
switch may be referenced by multiple axes. Each **joint** also
carries its own ``endstop`` reference — usually the same id as its
axis, but a dual-motor (gantry) axis whose second stepper declares
its own distinct ``endstop_pin`` gets its own id here, so the HAL
compiler can wire each gantry joint to its own physical switch
instead of collapsing them onto the axis's single switch (which
would leave a real second switch permanently unwired).

The ``tools`` list is the operator-facing view: every ``[extruder]``,
``[heater_bed]``, ``[heater_generic]``, ``[spindle]``, and
``[spindle_analog]`` becomes one Tool entry with the appropriate
``type`` discriminator. SpindleDigital tools expose the pins the HAL
compiler routes (``run_pin`` / ``speed_pin`` / ... for the digital
path, ``pwm_pin`` / ``enable_pin`` for the analog path); extruder /
heated_bed tools expose their
heater fields plus references into the separate ``temperature_sensors``
and ``fans`` lists.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from models.machineconfig import MachineConfigGraph
from core.homing_routine import homed_axes, parse_homing_routine
from core.z_tilt import collinear
from MachineConfigParser import (
    InvalidValueError,
    MissingEstopSectionError,
    derive_axis_letter,
    derive_heater_sensor_id,
    split_pin,
)
from models.machineconfig.HardwareJsonModels import (
    HardwareJson as _HardwareJsonModel,
    to_dict as _model_to_dict,
)
from .AxisBuilder import AxisBuilder, stepgen_scale

logger = logging.getLogger("backend.services.machineconfig.hardware_json_generator")


# ---------------------------------------------------------------------- #
# ID derivation                                                           #
# ---------------------------------------------------------------------- #


def _stepper_id(section_name: str) -> str:
    """Canonical id for a stepper entry.

    Derived from the Klipper section name. ``[stepper_x]`` ->
    ``stepper_x``; ``[stepper_x1]`` -> ``stepper_x1``; named
    extruders ``[extruder hotend]`` use the heater id so the
    cross-reference from the heater to its stepper is implicit.
    """
    return section_name


def _driver_id(graph: MachineConfigGraph, stepper_section: str) -> str:
    """Canonical id for a driver entry.

    The driver id is ``driver_<stepper_id>`` so a one-to-one
    relationship holds by default. Profiles with shared drivers
    (rare) can override later via a separate id policy.
    """
    return f"driver_{stepper_section}"


def _endstop_id(endstop_section: str) -> str:
    """Canonical id for an endstop record.

    One record per Klipper ``[endstop_switch NAME]`` section; the id
    is ``endstop_<NAME>``. Axes reference this id via
    ``Axis.endstop`` so the runtime can find the pin. The id is
    lower-cased to match the canonical ``^[a-z][a-z0-9_]*$``
    pattern enforced by the hardware.json v2 model.
    """
    return f"endstop_{endstop_section.lower()}"


def _heater_id(heater_section: str) -> str:
    """Canonical id for a heater entry.

    ``[heater_bed]`` -> ``heater_bed``; ``[heater_generic chamber]``
    -> ``heater_generic_chamber``; ``[extruder]`` -> ``heater_extruder``
    so the canonical id is uniform across all heater shapes.
    """
    if heater_section == "extruder":
        return "heater_extruder"
    if heater_section.startswith("heater_"):
        return heater_section
    return f"heater_{heater_section}"


def _temperature_sensor_id(heater_section: str) -> str:
    """Canonical id for a temperature sensor.

    Temperature sensors today are auto-discovered from the
    ``heater_pin``/``sensor_pin`` fields of heater-shaped sections,
    so the id matches the heater's id (minus the ``heater_`` prefix
    to keep the type-agnostic ``id`` namespace uniform across the
    heater, sensor, and fan derived from the same source section).
    """
    return derive_heater_sensor_id(heater_section)


def _fan_id(heater_section: str) -> str:
    """Canonical id for a fan entry.

    Driven by the ``fan`` field on a heater; the id is the
    ``fan_<heater_section>`` convention so the same fan is
    addressable by the same handle whether it's referenced from a
    heater or a future standalone controller.
    """
    if heater_section == "extruder":
        return "fan_extruder"
    if heater_section.startswith("heater_"):
        return f"fan_{heater_section}"
    return f"fan_heater_{heater_section}"


# ---------------------------------------------------------------------- #
# Endstop helper                                                          #
# ---------------------------------------------------------------------- #


def _endstop_record(endstop_section: str, pin: str) -> dict[str, Any]:
    """Build the top-level endstop record (one per Klipper switch).

    Mirrors the Klipper source shape: just ``{id, pin}``. The
    positional field (``Axis.pos``) and any behavioural tag are
    carried on the axis that hosts the switch; one record can be
    referenced by any number of axes.
    """
    return {
        "id": _endstop_id(endstop_section),
        "pin": pin,
    }


# ---------------------------------------------------------------------- #
# Estop payload                                                           #
# ---------------------------------------------------------------------- #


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


def _input_pin_payload(input_pin) -> dict[str, Any]:
    return {
        "id": input_pin.name,
        "pin": input_pin.pin,
        "rising_ngc": input_pin.rising_ngc,
        "falling_ngc": input_pin.falling_ngc,
        "rising_halpin_set": [{"output": o, "value": v} for o, v in input_pin.rising_halpin_set],
        "falling_halpin_set": [{"output": o, "value": v} for o, v in input_pin.falling_halpin_set],
    }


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


def _has_extruder(graph: MachineConfigGraph) -> bool:
    from models.machineconfig import Extruder

    return any(isinstance(h, Extruder) for h in graph.heaters.values())


def _input_shaper_payload(graph: MachineConfigGraph) -> dict[str, Any] | None:
    shaper = graph.input_shaper
    if shaper is None:
        return None
    return {
        "freq_x": shaper.freq_x, "freq_y": shaper.freq_y,
        "type_x": shaper.type_x, "type_y": shaper.type_y,
        "damping_x": shaper.damping_x, "damping_y": shaper.damping_y,
    }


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


def _filament_change_payload(graph: MachineConfigGraph) -> dict[str, Any] | None:
    """What ``M600`` does (``m600.ngc`` reads it from the INI): every
    machine with an extruder, ``[filament_change]`` or the defaults; the
    park position defaults to the X / Y minimum."""
    if not _has_extruder(graph):
        return None
    from models.machineconfig import FilamentChange

    change = graph.filament_change or FilamentChange()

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


def _ace_payload(graph: MachineConfigGraph) -> dict[str, Any] | None:
    """The ACE Pro (``[ace]``): the backend's values and the tool change's
    (``ace_change.ngc`` via the INI). The park spot defaults to the X / Y
    minimum, ``unload_length`` to ``bowden_length`` + 50."""
    ace = graph.ace
    if ace is None:
        return None

    def low(letter: str) -> float:
        return float(getattr(graph.steppers.get(letter), "position_min", None) or 0.0)

    cutter = ace.cutter_start_x is not None
    return {
        "serial": ace.serial,
        "toolhead_sensor": ace.toolhead_sensor,
        "hub_sensor": ace.hub_sensor,
        "bowden_length": ace.bowden_length,
        "feed_speed": ace.feed_speed,
        "retract_speed": ace.retract_speed,
        "approach_length": ace.approach_length,
        "approach_speed": ace.approach_speed,
        "unload_length": ace.unload_length if ace.unload_length is not None else ace.bowden_length + 50.0,
        "timeout": ace.timeout,
        "park_x": ace.park_x if ace.park_x is not None else low("x"),
        "park_y": ace.park_y if ace.park_y is not None else low("y"),
        "z_lift": ace.z_lift,
        "cutter": cutter,
        "cutter_start_x": ace.cutter_start_x or 0.0,
        "cutter_start_y": ace.cutter_start_y or 0.0,
        "cutter_end_x": ace.cutter_end_x or 0.0,
        "cutter_end_y": ace.cutter_end_y or 0.0,
        "cutter_speed": ace.cutter_speed,
        "cut_retract": ace.cut_retract,
        "sensor_to_nozzle": ace.sensor_to_nozzle,
        "load_speed": ace.load_speed,
        "purge_length": ace.purge_length,
        "purge_speed": ace.purge_speed,
    }


def _bed_mesh_payload(bed_mesh, graph: MachineConfigGraph | None = None) -> dict[str, Any] | None:
    """The top-level ``bed_mesh`` object, or ``None`` without ``[bed_mesh]``.
    ``mesh_min`` / ``mesh_max`` default to the X / Y travel;
    ``probe_min_z`` is ``[stepper_z] position_min``."""
    if bed_mesh is None:
        return None
    steppers = graph.steppers if graph is not None else {}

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


def _tool_length_sensor_payload(sensor) -> dict[str, Any] | None:
    """The top-level ``tool_length_sensor`` object, or ``None`` when the
    machine declared no ``[tool_length_sensor]`` section."""
    if sensor is None:
        return None
    return {"pin": sensor.pin}


# ---------------------------------------------------------------------- #
# Tool payload                                                            #
# ---------------------------------------------------------------------- #


def _friendly_tool_name(tool_id: str, tool_type: str) -> str:
    """Return the operator-facing chip label for a tool entry.

    The frontend ToolPanel renders this string verbatim in the
    header chip row. The id remains the canonical machine handle;
    the name is purely cosmetic and can be edited later via a
    profile override without touching the graph.
    """
    # Strip the ``heater_`` prefix that the canonical id carries so
    # the operator sees ``bed`` rather than ``heater_bed`` on the
    # chip. SpindleDigital tools get a parenthetical so two spindles on
    # one machine are visually distinguishable.
    bare = tool_id
    if bare.startswith("heater_"):
        bare = bare[len("heater_"):]
    if tool_type == "spindle_analog":
        return f"{bare.replace('_', ' ').title()} (Analog)"
    if tool_type == "spindle_digital":
        return f"{bare.replace('_', ' ').title()} (Digital)"
    return bare.replace("_", " ").title()


def _tool_payload_from_heater(heater_section: str, h) -> dict[str, Any]:
    """Build a Tool entry from a Klipper heater-shaped section.

    ``[extruder]`` becomes ``type: "extruder"``; everything else
    (``[heater_bed]``, ``[heater_generic]``, ...) becomes
    ``type: "heated_bed"``. The id stays the canonical
    ``_heater_id`` form so existing references (PID alias mapping,
    HAL wiring) keep working unchanged.

    The ``sensor`` and ``fan`` fields are string references the
    cross-reference validator resolves into ``temperature_sensors``
    and ``fans`` respectively — neither record is embedded in the
    tool entry.
    """
    is_extruder = heater_section == "extruder" or heater_section.startswith("extruder")
    tool_type = "extruder" if is_extruder else "heated_bed"
    tool_id = _heater_id(heater_section)
    return {
        "id": tool_id,
        "name": _friendly_tool_name(tool_id, tool_type),
        "type": tool_type,
        "sensor": _temperature_sensor_id(heater_section),
        "heater_pin": h.heater_pin,
        "fan": _fan_id(heater_section) if h.heater_pin else None,
        "control": h.control,
        "min_temp": h.min_temp,
        "max_temp": h.max_temp,
        # Carried for the HAL compiler (heater.md § 3 emits these as
        # the loop's INI section); the UI ignores them.
        "pid_kp": _fmt_float(getattr(h, "pid_Kp", None)),
        "pid_ki": _fmt_float(getattr(h, "pid_Ki", None)),
        "pid_kd": _fmt_float(getattr(h, "pid_Kd", None)),
        "max_power": _fmt_float(getattr(h, "max_power", None)),
        "min_extrude_temp": _fmt_float(getattr(h, "min_extrude_temp", None)),
        "pressure_advance": _fmt_float(getattr(h, "pressure_advance", None)) or None,
        "pressure_advance_smooth_time": (
            _fmt_float(getattr(h, "pressure_advance_smooth_time", None)) if getattr(h, "pressure_advance", 0) else None),
        "filament_diameter": _fmt_float(getattr(h, "filament_diameter", None)),
        "nozzle_diameter": _fmt_float(getattr(h, "nozzle_diameter", None)),
    }


def _tool_payload_from_spindle_analog(spindle) -> dict[str, Any]:
    """Build a Tool entry for the ``[spindle_analog]`` section.

    Analog spindle — no RPM feedback path. The ToolPanel renders
    the analog card (Set Speed + Enable / Disable) and the HAL
    generator wires ``pwm_pin`` + ``enable_pin`` onto a Remora PWM
    module.
    """
    return {
        "id": "spindle_analog",
        "name": _friendly_tool_name("spindle_analog", "spindle_analog"),
        "type": "spindle_analog",
        "pwm_pin": spindle.pwm_pin,
        "enable_pin": spindle.enable_pin,
        "min_rpm": spindle.min_rpm,
        "max_rpm": spindle.max_rpm,
    }


def _tool_payload_from_spindle_digital(spindle_id: str, spindle) -> dict[str, Any]:
    """Build a Tool entry for one ``[spindle ...]`` section.

    Digital spindle — declares **pins**, not a protocol
    (`.agent/component/digital_spindle.md` § 2): the `<mcu_id>:`
    prefix on each pin says which controller (a VFD on RS-485, an
    EtherCAT drive, ...) carries it, and only that MCU's router
    mapper — not this component — knows how the pin becomes real
    HAL. The runtime's own ``SpindleDigitalMapper`` addresses this
    tool by a fixed naming convention off its ``id`` suffix
    (``spindle-at-speed<suffix>`` etc.) and never reads these pin
    fields; they exist purely as routing data for the HAL compiler.

    ``spindle_id`` is the canonical id (``spindle_digital`` for the
    bare ``[spindle]`` form, ``spindle_digital_test`` for
    ``[spindle test]``, ...). Each instance gets its own tool
    record so the runtime can address them independently.
    """
    return {
        "id": spindle_id,
        "name": _friendly_tool_name(spindle_id, "spindle_digital"),
        "type": "spindle_digital",
        "min_rpm": spindle.min_rpm,
        "max_rpm": spindle.max_rpm,
        "spindle_number": spindle.spindle_number,
        "rpm_scale": spindle.rpm_scale,
        "run_pin": spindle.run_pin,
        "reverse_pin": spindle.reverse_pin,
        "speed_pin": spindle.speed_pin,
        "speed_fb_pin": spindle.speed_fb_pin,
        "at_speed_pin": spindle.at_speed_pin,
        "fault_pin": spindle.fault_pin,
        "is_connected_pin": spindle.is_connected_pin,
        "error_count_pin": spindle.error_count_pin,
    }


def _temperature_sensor_payload(heater_section: str, h) -> dict[str, Any]:
    """Build a temperature sensor entry from the heater's sensor_pin + sensor_type."""

    return {
        "id": _temperature_sensor_id(heater_section),
        "pin": h.sensor_pin,
        "type": h.sensor_type,
    }


#: The host monitor's CPU temperature pin (Remora-m8p RPiMonitor).
HOST_TEMP_PIN = "rpi-monitor.cpu-temp"


def _standalone_sensor_payload(graph: MachineConfigGraph, sensor) -> dict[str, Any]:
    """``[temperature_sensor NAME]`` -> ``temperature_sensors[]``. The
    pin-less kinds get the pin they read: the host monitor's HAL pin, or
    the Remora board (its MCU id) whose own temperature is read."""
    pin = sensor.sensor_pin
    if sensor.sensor_type == "temperature_host":
        pin = HOST_TEMP_PIN
    elif sensor.sensor_type == "temperature_mcu":
        pin = next(
            (mcu_id for mcu_id, mcu in graph.mcus.items() if getattr(mcu, "connection", None) == "remora-spi"),
            next(iter(graph.mcus), "mcu"),
        )
    record: dict[str, Any] = {"id": sensor.name, "pin": pin, "type": sensor.sensor_type}
    if sensor.thermal_zone is not None:
        record["thermal_zone"] = sensor.thermal_zone
    return record


def _fan_payload(heater_section: str, h) -> dict[str, Any]:
    """Build a fan entry from a heater's heater_pin.

    The fan id is conventional (``fan_<heater_id>``). ``kind: "part"``
    — this placeholder is operator/G-code commandable, same as a real
    dedicated ``[fan]`` section (`.agent/component/fan.md`), just
    piggybacking on the heater's own output pin.
    """
    return {
        "id": _fan_id(heater_section),
        "pin": h.heater_pin,
        "kind": "part",
    }


def _standalone_fan_payload(fan_section: str, fan) -> dict[str, Any]:
    """Build a fan entry from a dedicated ``[fan]`` Klipper section.

    The id is the canonical ``derive_fan_name(section_header)`` form
    (``fan``, ``fan_generic``, ``fan_generic_part_cooling``, ...). The
    runtime Python controllers address the fan by this id; the
    ``_fan_id`` helper (heater-derived) is reserved for fans that
    piggyback on a heater's ``heater_pin``.

    ``kind: "part"`` — operator/G-code commandable
    (`.agent/component/fan.md`'s "part" kind); `FanHalMapper` gives it
    its own direct pin route and `webgui_connections.hal` binding
    regardless of whether any heater also references it.
    """
    payload: dict[str, Any] = {
        "id": fan.name or fan_section,
        "pin": fan.pin,
        "kind": "part",
    }
    if fan.max_power is not None:
        # ``max_power`` (0.0–1.0) is the PWM duty-cycle ceiling. The
        # Remora board JSON uses an 8-bit ``pwm_max`` field; the
        # ``config_txt`` generator reads ``max_power`` and scales it.
        # Persisting it here lets the runtime reconstruct the same
        # mapping without re-reading ``config.txt``.
        payload["max_power"] = round(float(fan.max_power), 4)
    if fan.shutdown_speed is not None:
        payload["shutdown_speed"] = round(float(fan.shutdown_speed), 4)
    return payload


def _heater_fan_payload(heater_fan_section: str, heater_fan) -> dict[str, Any]:
    """Build a fan entry from a ``[heater_fan <name>]`` Klipper section.

    ``kind: "heater"`` — never operator/G-code commandable; the HAL
    wires it straight off the referenced heater's own sensor reading
    (`.agent/component/fan.md` § 3's "kind: heater" chain), so unlike
    every other fan it gets no `webgui_connections.hal` binding at
    all. ``heater`` resolves the *raw* Klipper heater section name
    (`"extruder"`, `"heater_bed"`, ...) to this compiler's canonical
    tool id via :func:`_heater_id` — the same resolution every other
    heater cross-reference in this file already goes through.
    """
    payload: dict[str, Any] = {
        "id": heater_fan.name or heater_fan_section,
        "pin": heater_fan.pin,
        "kind": "heater",
        "heater": _heater_id(heater_fan.heater),
    }
    if heater_fan.heater_temp is not None:
        payload["heater_temp"] = round(float(heater_fan.heater_temp), 4)
    if heater_fan.fan_speed is not None:
        payload["fan_speed"] = round(float(heater_fan.fan_speed), 4)
    if heater_fan.max_power is not None:
        payload["max_power"] = round(float(heater_fan.max_power), 4)
    if heater_fan.shutdown_speed is not None:
        payload["shutdown_speed"] = round(float(heater_fan.shutdown_speed), 4)
    return payload


# ---------------------------------------------------------------------- #
# Stepper payload                                                         #
# ---------------------------------------------------------------------- #


def _stepper_payload(stepper_section: str, stepper) -> dict[str, Any]:
    """Build a joint entry's payload dict.

    Motion-envelope fields (``position_min``, ``position_max``,
    ``position_endstop``) live on the owning ``Axis`` — not here.
    The joint record carries only the per-motor identity and
    scaling: the driver id, the three pin fields, ``microsteps``,
    ``rotation_distance``, and the optional ``homing_speed``.

    ``joint_number`` is filled in by ``build_hardware_json`` after
    the joint_records list is assembled so the numbering can walk
    the canonical axis order; it starts as ``None`` here and is
    re-stamped before the payload is returned. The driver id is
    ``driver_<stepper_id>`` so a one-to-one relationship holds by
    default.
    """
    return {
        "id": _stepper_id(stepper_section),
        "joint_number": None,
        "driver": _driver_id(None, stepper_section),
        "step_pin": stepper.step_pin,
        "dir_pin": stepper.dir_pin,
        "enable_pin": stepper.enable_pin,
        "microsteps": stepper.microsteps,
        "rotation_distance": _fmt_float(stepper.rotation_distance),
        "full_steps_per_rotation": getattr(stepper, "full_steps_per_rotation", None),
        "gear_ratio": _fmt_float(getattr(stepper, "gear_ratio", None)),
        "homing_speed": _fmt_float(getattr(stepper, "homing_speed", None)),
        "second_homing_speed": _fmt_float(getattr(stepper, "second_homing_speed", None)),
        "homing_retract_dist": _fmt_float(getattr(stepper, "homing_retract_dist", None)),
        "homing_positive_dir": getattr(stepper, "homing_positive_dir", None),
        "deadband": _fmt_float(getattr(stepper, "deadband", None)),
        "pgain": _fmt_float(getattr(stepper, "pgain", None)),
    }


def _fmt_float(value: float | None) -> float | None:
    """Format a float, returning None for missing values."""
    if value is None:
        return None
    return round(float(value), 4)


# ---------------------------------------------------------------------- #
# Driver payload                                                          #
# ---------------------------------------------------------------------- #


def _driver_payload(driver_id: str, stepper, tmc=None) -> dict[str, Any]:
    """Build a driver entry.

    A driver is the chip-level wiring (TMC2209, etc.). ``tmc`` is the
    matching ``[tmc2209 stepper_x]`` record from ``graph.tmc2209s``
    (keyed by stepper *section* name) when the profile declares one;
    its settings are copied through so nothing the operator wrote is
    lost. Profiles with no driver section still emit the record with
    every field ``None`` — the id is what the joint references.
    Future parser support for other driver types extends this helper.
    """
    return {
        "id": driver_id,
        "type": "TMC2209",
        "uart_pin": getattr(tmc, "uart_pin", None),
        "run_current": _fmt_float(getattr(tmc, "run_current", None)),
        "microsteps": getattr(tmc, "microsteps", None),
        "stealthchop_threshold": getattr(tmc, "stealthchop_threshold", None),
        "interpolate": getattr(tmc, "interpolate", None),
        "hold_current": _fmt_float(getattr(tmc, "hold_current", None)),
        "sense_resistor": _fmt_float(getattr(tmc, "sense_resistor", None)),
        "diag_pin": getattr(tmc, "diag_pin", None),
        "stall_sensitivity": getattr(tmc, "driver_sgthrs", None),
    }


# ---------------------------------------------------------------------- #
# Axis payload                                                            #
# ---------------------------------------------------------------------- #


def _axis_payload(
    letter: str,
    joint_numbers: list[int],
    endstop_id: str | None,
    position_max: float | None,
    position_endstop: float | None,
    position_min: float | None = None,
    max_velocity: float | None = None,
    max_acceleration: float | None = None,
) -> dict[str, Any]:
    """Build an axis entry.

    The axis is identified by its canonical LinuxCNC ``letter`` —
    ``x``, ``y``, ``z``, ``a``, ... — emitted as the string ``id``
    field. ``joint_numbers`` lists every joint that drives the axis
    (one element for a single-motor axis; multiple for a multi-motor
    axis like a dual-motor Y).

    ``endstop_id`` is a single string id referencing a top-level
    ``Endstop`` record (or ``None`` when the axis has no endstop);
    one endstop record can be referenced by multiple axes.
    ``position_endstop`` carries ``stepper.position_endstop`` (or
    the ``[endstop_switch] position`` override) so the runtime can
    validate the homing sequence without re-reading the source
    profile. ``position_min`` / ``position_max`` carry the axis
    travel limits (from the primary stepper's fields of the same
    name). ``max_velocity`` (mm/s) / ``max_acceleration`` (mm/s²) are
    the axis limits ``AxisBuilder`` derives — the exact values written
    to ``machine.ini``'s ``[AXIS_*] MAX_VELOCITY``/``MAX_ACCELERATION``,
    so the UI and LinuxCNC never disagree. Fields with ``None`` values
    are dropped during serialisation.
    """
    return {
        "id": letter.lower(),
        "joint_numbers": joint_numbers,
        "endstop": endstop_id,
        "position_min": position_min,
        "position_max": position_max,
        "position_endstop": position_endstop,
        "max_velocity": max_velocity,
        "max_acceleration": max_acceleration,
    }


# ---------------------------------------------------------------------- #
# Build + write                                                           #
# ---------------------------------------------------------------------- #


def build_hardware_json(
    graph: MachineConfigGraph,
    machine_name: str,
) -> dict[str, Any]:
    """Build the hardware.json v2 payload from a parsed Klipper graph.

    Walks the graph, derives ids for every entity, emits one endstop
    record per switch (with the inferred ``type`` for the runtime),
    and lets the strict :class:`HardwareJson` model validate the
    cross-references.

    Raises :class:`pydantic.ValidationError` if any reference is
    unresolved. The exception handler in the router converts that
    into the structured 400 envelope for the toast channel.

    Raises :class:`MissingEstopSectionError` when ``graph.estop`` is
    ``None`` — this is deliberately where "every machine configuration
    must declare exactly one [estop] section" is enforced, not in
    :class:`MachineConfigParser` itself. Raw section-level parsing
    (and its ~60 narrowly-scoped grammar tests) stays lenient; this
    function is "assemble the complete, deployable machine", the same
    layer :class:`MachineValidator`'s ``E_NO_MCU`` rule already lives
    at for the analogous "machine has no MCU at all" case. The "at
    most one" half needs no code at all — :mod:`configparser`'s own
    strict duplicate-section check already rejects a second bare
    ``[estop]``.
    """

    if graph.estop is None:
        raise MissingEstopSectionError()

    axes_letters = AxisBuilder(graph).build()
    # The LinuxCNC ``Axis`` list is in canonical order (X, Y, Z, ...).
    # We re-derive the letter from the Axis object so the iteration
    # below matches the consumer's expectations.
    letters_in_order = [axis.letter.lower() for axis in axes_letters]
    # Same limits machine.ini gets — see ``_axis_payload``.
    # A non-positive limit means "not set" (e.g. the synthesised
    # extruder axis), so it is dropped rather than shipped as 0.
    limits_by_letter = {
        axis.letter.lower(): (
            axis.max_velocity if axis.max_velocity > 0 else None,
            axis.max_acceleration if axis.max_acceleration > 0 else None,
        )
        for axis in axes_letters
    }

    # Joint records — one per Klipper stepper section. Emitted under
    # the ``joints`` top-level key on the wire (the legacy name was
    # ``steppers``; the field was renamed to match LinuxCNC's joint
    # vocabulary since the payload already mirrors the per-motor
    # ``[JOINT_N]`` granularity).
    # ``graph.steppers`` is keyed by section suffix (``x``, ``y``,
    # ``y1``, ...) — NOT by axis letter, since a dual-motor axis has
    # more than one entry sharing the same ``stepper.axis``. The id
    # is built from that dict key (not ``stepper.section_name``,
    # which reconstructs ``f"stepper_{stepper.axis}"`` and would
    # collide for every extra motor on one axis) so naming stays
    # unique across the joints / drivers lists.
    joint_records: list[dict[str, Any]] = []
    joint_id_by_letter: dict[str, str] = {}
    for letter, stepper in graph.steppers.items():
        payload = _stepper_payload(f"stepper_{letter}", stepper)
        joint_records.append(payload)
        joint_id_by_letter[letter.lower()] = payload["id"]

    # Driver records — one per joint. When the parser learns
    # about other driver types we extend the lookup.
    # ``graph.tmc2209s`` is keyed by stepper *section* name
    # ("stepper_x"); ``graph.steppers`` by letter ("x").
    driver_records: list[dict[str, Any]] = [
        _driver_payload(
            payload["driver"],
            stepper,
            graph.tmc2209s.get(f"stepper_{letter}"),
        )
        for payload, (letter, stepper) in zip(joint_records, graph.steppers.items())
    ]

    # Axis records — one per unique axis letter. Multi-motor axes
    # share the letter; the underlying joints are still listed
    # individually. Each axis carries one ``endstop`` reference,
    # one ``position_max``, and one ``position_endstop``. The
    # ``position_max`` is lifted from the primary stepper of the
    # letter; the endstop reference and ``position_endstop`` are
    # populated by the two passes below; a separate
    # ``[endstop_switch NAME]`` section takes precedence over the
    # inline form (a Klipper config can override the inferred
    # ``<AXIS>_MIN`` name).
    axis_state: dict[str, dict[str, Any]] = {
        letter: {
            "endstop_id": None,
            "position_min": None,
            "position_max": None,
            "position_endstop": None,
        }
        for letter in letters_in_order
    }
    endstop_records: list[dict[str, Any]] = []

    # 0. ``position_max`` / ``position_endstop`` lift — take both
    #    axis-coordinate values from the primary (first) stepper of
    #    each axis letter. For multi-motor axes all joints share the
    #    same axis-level motion envelope; the first is canonical.
    #    ``None`` on axes whose primary stepper omits the fields.
    #    ``position_endstop`` may be overridden later by an explicit
    #    ``[endstop_switch] position:`` override (path 2 below).
    for letter in letters_in_order:
        stepper = graph.steppers.get(letter)
        if stepper is not None:
            axis_state[letter]["position_min"] = getattr(stepper, "position_min", None)
            axis_state[letter]["position_max"] = stepper.position_max
            axis_state[letter]["position_endstop"] = (
                stepper.position_endstop
            )

    # 1. Inline endstops declared on ``[stepper_X]`` via
    #    ``endstop_pin: ...`` + optional ``position_endstop: ...``.
    #    The Klipper switch name defaults to ``<AXIS>_MIN`` (the
    #    LinuxCNC convention) when no explicit ``[endstop_switch]``
    #    section overrides it. Each switch becomes one top-level
    #    record; the owning axis gains an ``endstop`` reference and
    #    a ``position_endstop``.
    #
    #    A pin shared by several steppers (the reference PrintNC
    #    wires ONE switch read by both X and Z) collapses onto the
    #    FIRST record: the record is keyed by physical pin, and every
    #    sharing axis references that one id — mirroring how the HAL
    #    compiler routes a shared switch (one writer, many readers)
    #    and keeping the validator's E_PIN_CONFLICT gate honest.
    # ``joint_endstop_id_by_key`` mirrors ``axis_state[*]["endstop_id"]``
    # but keyed by the stepper's OWN dict key ("y", "y1", ...), not the
    # axis letter — a dual-motor axis has more than one stepper, and
    # ``axis_state`` only has room for one id per axis letter (the
    # primary/first joint's, kept for backward compatibility). Without
    # this, a second stepper's own ``endstop_pin`` (e.g. ``stepper_y1``
    # declaring its own switch for gantry squaring) would still get an
    # ``Endstop`` record here, but nothing would ever reference it —
    # ``letter.lower() in axis_state`` is False for a key like ``"y1"``
    # (that's never a canonical axis letter), so the assignment below
    # used to be silently skipped and the real second switch never
    # reached any joint.
    joint_endstop_id_by_key: dict[str, str] = {}
    inline_endstop_names: set[str] = set()
    inline_endstop_ids_by_pin: dict[tuple[str | None, str], str] = {}
    for letter, stepper in graph.steppers.items():
        if stepper.endstop_pin is None:
            continue
        mcu_prefix, raw_pin = split_pin(stepper.endstop_pin)
        if raw_pin is not None:
            shared_id = inline_endstop_ids_by_pin.get((mcu_prefix, raw_pin))
            if shared_id is not None:
                joint_endstop_id_by_key[letter] = shared_id
                if letter.lower() in axis_state:
                    axis_state[letter.lower()]["endstop_id"] = shared_id
                continue
        endstop_section = f"{letter.upper()}_MIN"
        if endstop_section in inline_endstop_names:
            continue
        endstop_records.append(
            _endstop_record(endstop_section, stepper.endstop_pin)
        )
        inline_endstop_names.add(endstop_section)
        if raw_pin is not None:
            inline_endstop_ids_by_pin[(mcu_prefix, raw_pin)] = _endstop_id(
                endstop_section
            )
        joint_endstop_id_by_key[letter] = _endstop_id(endstop_section)
        if letter.lower() in axis_state:
            axis_state[letter.lower()]["endstop_id"] = _endstop_id(
                endstop_section
            )
            axis_state[letter.lower()]["position_endstop"] = (
                stepper.position_endstop
            )

    # 2. Separate ``[endstop_switch NAME]`` sections. These take
    #    precedence over the inline form (a Klipper config can
    #    override the inferred ``<AXIS>_MIN`` name with an
    #    explicit one). Inline switches with the same name are
    #    skipped above. The owning axis is derived from
    #    ``EndstopSwitch.stepper.axis``; the owning *joint* (for
    #    ``joint_endstop_id_by_key``) needs the stepper's own dict key,
    #    which the graph only exposes by identity, not by name — same
    #    "more than one stepper per axis letter" gap as path 1 above.
    stepper_key_by_identity = {id(s): key for key, s in graph.steppers.items()}
    for endstop_name, endstop in graph.endstop_switches.items():
        if not endstop.stepper:
            continue
        axis_letter = endstop.stepper.axis.lower()
        if endstop.pin is not None:
            endstop_records.append(_endstop_record(endstop_name, endstop.pin))
        stepper_key = stepper_key_by_identity.get(id(endstop.stepper))
        if stepper_key is not None:
            joint_endstop_id_by_key[stepper_key] = _endstop_id(endstop_name)
        if axis_letter in axis_state:
            axis_state[axis_letter]["endstop_id"] = _endstop_id(endstop_name)
            # ``[endstop_switch] position`` wins when explicitly set;
            # otherwise fall back to the stepper's
            # ``position_endstop`` (which path 1 would have
            # inherited), and finally to whatever path 1 already
            # recorded (None for axes with no inline endstop).
            if endstop.position is not None:
                axis_state[axis_letter]["position_endstop"] = endstop.position
            elif axis_state[axis_letter]["position_endstop"] is None:
                axis_state[axis_letter]["position_endstop"] = (
                    endstop.stepper.position_endstop
                )

    # Stamp each joint record with its OWN endstop reference — see
    # ``joint_endstop_id_by_key`` above. A joint whose stepper declared
    # no endstop of its own (the common case: only the axis's primary
    # stepper carries a switch) simply gets ``None``, same as before
    # this field existed.
    for record, (letter, _stepper) in zip(joint_records, graph.steppers.items()):
        record["endstop"] = joint_endstop_id_by_key.get(letter)

    # Stamp ``joint_number`` on every joint record in canonical
    # order: all X joints first, then Y, then Z, then A (extruders),
    # in declaration order within each letter. The number mirrors
    # the LinuxCNC-side ``Joint.joint_number`` so the runtime can map
    # a wire ``joint_number`` to ``remora.joint.{N}.scale`` etc.
    # deterministically regardless of the order the user wrote the
    # Klipper stepper sections in. This must run BEFORE the
    # axis-records assembly so each axis record can carry its
    # ``joint_numbers`` list.
    joint_number_by_letter: dict[str, int] = {}
    joint_number = 0
    for letter in letters_in_order:
        for letter_key, stepper in graph.steppers.items():
            if stepper.axis.lower() != letter:
                continue
            joint_id = joint_id_by_letter.get(letter_key)
            if joint_id is None:
                continue
            for record in joint_records:
                if record["id"] == joint_id:
                    record["joint_number"] = joint_number
                    joint_number_by_letter[letter_key] = joint_number
                    joint_number += 1
                    break

    # Now assemble the axis records with their endstop references
    # and lifted motion-envelope fields. Each axis record is keyed
    # by its canonical LinuxCNC letter (``id``) and lists every
    # driving joint by integer ``joint_numbers``.
    #
    # Note: only stepper-derived letters become axes here. The
    # extruder axis (``a``) is synthesised by ``AxisBuilder`` with
    # an empty joint list — we skip it and create the extruder
    # axis explicitly below from the synthesised extruder joint
    # records.
    axes_records: list[dict[str, Any]] = []
    for letter in letters_in_order:
        joint_numbers = [
            joint_number_by_letter[name]
            for name, stepper in graph.steppers.items()
            if stepper.axis.lower() == letter
            and name in joint_number_by_letter
        ]
        # Skip letters whose only axis came from the extruder
        # synthesis (AxisBuilder creates an empty ``a`` axis when
        # an extruder exists; we don't want that empty axis on the
        # wire because the extruder gets its own axis built from
        # the synthesised joint records below).
        if not joint_numbers:
            continue
        state = axis_state[letter]
        axes_records.append(
            _axis_payload(
                letter,
                joint_numbers,
                state["endstop_id"],
                state["position_max"],
                state["position_endstop"],
                state["position_min"],
                *limits_by_letter.get(letter, (None, None)),
            )
        )

    # Tool records — one per Klipper heater-shaped section plus one
    # per spindle variant. The temperature_sensors[] and fans[]
    # top-level lists keep getting seeded from heater-shaped
    # sections so the chart and the runtime fan registry don't
    # regress.
    tool_records: list[dict[str, Any]] = []
    temperature_sensor_records: list[dict[str, Any]] = []
    fan_records: list[dict[str, Any]] = []
    # A heater's auto-derived "fan" (below) always shares its own
    # heater_pin — real (one physical output can't drive two logical
    # signals), but the *compiler's* doing, not the operator's
    # (W_FAN_SHARES_HEATER_PIN warns, never blocks). The assembler
    # itself never silently merges a physical-pin collision without
    # explicit permission (`HalAssembler._merge_override_duplicates` —
    # by design, so a genuine operator typo is never silently
    # papered over) — so since the compiler is the one creating this
    # particular collision, the compiler is also the one that has to
    # supply the permission, the same way an operator would by hand.
    # Without this, the heater's own PID output and its placeholder
    # fan route as two independent `config.txt` PWM modules pointing
    # at one physical pin — invalid firmware, not just cosmetic.
    auto_duplicate_pin_overrides: set[str] = set()
    for heater_section, heater in graph.heaters.items():
        tool_records.append(_tool_payload_from_heater(heater_section, heater))
        if heater.sensor_pin:
            temperature_sensor_records.append(
                _temperature_sensor_payload(heater_section, heater)
            )
        if heater.heater_pin:
            fan_records.append(_fan_payload(heater_section, heater))
            mcu_id, pin_id = split_pin(heater.heater_pin)
            if pin_id is not None:
                auto_duplicate_pin_overrides.add(f"{mcu_id or 'mcu'}:{pin_id}")
    # ``[temperature_sensor NAME]``: a reading no heater claims, shown in
    # the temperature plot (`.agent/component/temperature_sensor.md`).
    for sensor in graph.temperature_sensors.values():
        temperature_sensor_records.append(_standalone_sensor_payload(graph, sensor))
    if graph.spindle_analog is not None:
        tool_records.append(_tool_payload_from_spindle_analog(graph.spindle_analog))
    for spindle_id, spindle in graph.spindle_digitals.items():
        tool_records.append(
            _tool_payload_from_spindle_digital(spindle_id, spindle)
        )

    # Synthesise one joint entry per extruder tool. The extruder
    # lives under ``heaters`` on the Klipper side rather than as a
    # ``[stepper_*]`` section, so it never appears in
    # ``graph.steppers``; we add a synthetic joint record here so
    # the wire ``joints[]`` is a complete enumeration (matches the
    # LinuxCNC-side ``Joint`` list produced by ``AxisBuilder``).
    # Each extruder joint carries the extruder's pins + scaling
    # fields, exactly like a regular stepper, and an id matching its
    # ``tools[]`` entry. Its driver is set only when the profile
    # declares a ``[tmc2209 extruder]`` section.
    from models.machineconfig import Extruder
    extruder_joint_records: list[dict[str, Any]] = []
    for tool in tool_records:
        if tool.get("type") != "extruder":
            continue
        # Find the matching Extruder object on the graph by tool id.
        extruder_obj = None
        for section, h in graph.heaters.items():
            if not isinstance(h, Extruder):
                continue
            if _heater_id(section) == tool["id"]:
                extruder_obj = h
                break
        if extruder_obj is None:
            # Shouldn't happen — an ``extruder``-typed tool always
            # has a matching ``Extruder`` instance on the graph —
            # but skipping is safer than crashing the compile.
            continue
        # A ``[tmc2209 extruder]`` section is the extruder motor's
        # driver; emit it like a stepper's so its settings are not lost.
        extruder_tmc = graph.tmc2209s.get(section)
        extruder_driver_id = None
        if extruder_tmc is not None:
            extruder_driver_id = _driver_id(graph, section)
            driver_records.append(
                _driver_payload(extruder_driver_id, extruder_obj, extruder_tmc)
            )
        extruder_joint_records.append(
            {
                "id": tool["id"],
                "joint_number": joint_number,
                "driver": extruder_driver_id,
                "step_pin": getattr(extruder_obj, "step_pin", None),
                "dir_pin": getattr(extruder_obj, "dir_pin", None),
                "enable_pin": getattr(extruder_obj, "enable_pin", None),
                "microsteps": getattr(extruder_obj, "microsteps", None),
                "rotation_distance": _fmt_float(
                    getattr(extruder_obj, "rotation_distance", None)
                ),
            }
        )
        joint_number += 1
    joint_records.extend(extruder_joint_records)

    # Now that all joint records (steppers + synthesised extruders)
    # exist, create the extruder axis (canonical letter ``a``) and
    # append it to ``axes_records``. The earlier stepper-only loop
    # skipped letters with no steppers — the synthesised extruder
    # axis was deliberately excluded there because it would have
    # an empty ``joint_numbers`` list. We build it here from the
    # freshly-stamped extruder joint numbers.
    if extruder_joint_records:
        extruder_joint_numbers = [r["joint_number"] for r in extruder_joint_records]
        axes_records.append(
            _axis_payload(
                "a",
                extruder_joint_numbers,
                None,
                None,
                None,
                None,
                *limits_by_letter.get("a", (None, None)),
            )
        )

    # Standalone fan sections (``[fan]``, ``[fan_generic foo]``) become
    # their own ``fans`` records keyed by the canonical id. The id is
    # what the runtime Python controllers address symbolically, so
    # naming is the contract.
    for fan_section, fan in graph.fans.items():
        fan_records.append(_standalone_fan_payload(fan_section, fan))

    # ``[heater_fan <name>]`` sections land in the same ``fans[]`` list
    # (``kind: "heater"`` is the discriminator) so `tools[].fan` /
    # cross-reference validation stays a single mechanism — they just
    # never get referenced by a tool the way a "part" fan is.
    for heater_fan_section, heater_fan in graph.heater_fans.items():
        fan_records.append(_heater_fan_payload(heater_fan_section, heater_fan))

    # HAL type from the MCU section if present. With multi-MCU the
    # decision collapses to "remora" if any remora transport is
    # declared, otherwise the first declared MCU's transport (which
    # the HAL generator maps to "parallel" via
    # :func:`connection_to_hal_type`). The legacy back-compat
    # property :attr:`MachineConfigGraph.mcu` returns the first
    # entry, which matches the historical single-MCU flow.
    hal_type = "remora"
    primary_mcu = graph.mcu if hasattr(graph, "mcu") else None
    if primary_mcu is not None:
        hal_type = getattr(primary_mcu, "hal_type", "remora")
    # Multi-MCU inventory — every declared section becomes an
    # :class:`McuInfo` record. ``connection`` is the discriminator
    # consumers branch on (no derived ``is_remora`` flag). ``board``
    # and the RS-485 serial trio are surfaced exactly as declared —
    # absent serial keys stay out of the payload so the vfdmod
    # router applies its documented defaults. The list is empty when
    # the profile declares no MCU at all (back-compat: a v2 consumer
    # that never added the field sees ``[]``).
    mcu_records: list[dict[str, Any]] = []
    for name, mcu in graph.mcus.items():
        mcu_record: dict[str, Any] = {
            "id": name,
            "connection": mcu.connection,
            "interface": mcu.interface,
            "board": mcu.board,
        }
        if mcu.baud_rate is not None:
            mcu_record["baud_rate"] = mcu.baud_rate
        if mcu.node_id is not None:
            mcu_record["node_id"] = mcu.node_id
        if mcu.parity is not None:
            mcu_record["parity"] = mcu.parity
        # Board-side reset pin + host side of a remora-spi link — only
        # what was declared.
        for key in (
            "board_reset_pin", "spi_freq", "spi_clk_div", "pru_base_freq", "step_rate",
            "spi_cs_pin", "spi_cs_chip", "reset_pin", "reset_chip", "sync_config", "chip",
            "can_bitrate", "can_status_bit", "canbus_uuid", "can_node", "can_hub",
            "mandatory",
        ):
            value = getattr(mcu, key)
            if value is not None:
                mcu_record[key] = value
        mcu_records.append(mcu_record)

    # Validate the structured payload against the strict model.
    # The cross-reference validator runs here and surfaces any
    # unresolved id as a single ValueError with the full list.
    payload = {
        "version": "2.2",
        "machine": machine_name,
        "source": "KlipperToLinuxCNCCompiler",
        "kinematics": graph.printer.kinematics if graph.printer else "cartesian",
        "hal_type": hal_type,
        "max_velocity": _fmt_float(getattr(graph.printer, "max_velocity", None)),
        "max_accel": _fmt_float(getattr(graph.printer, "max_accel", None)),
        "max_z_velocity": _fmt_float(getattr(graph.printer, "max_z_velocity", None)),
        "max_z_accel": _fmt_float(getattr(graph.printer, "max_z_accel", None)),
        "estop": _estop_payload(graph.estop),
        "probe": _probe_payload(graph.probe),
        "bed_mesh": _bed_mesh_payload(graph.bed_mesh, graph),
        "firmware_retraction": _firmware_retraction_payload(graph),
        "input_shaper": _input_shaper_payload(graph),
        "skew_correction": ({"xy_factor": graph.skew_xy_factor} if graph.skew_xy_factor is not None else None),
        "adxl345": _adxl345_payload(graph),
        "filament_change": _filament_change_payload(graph),
        "ace": _ace_payload(graph),
        "z_tilt": _z_tilt_payload(graph, axes_records),
        "z_virtual_endstop": _z_virtual_endstop_payload(graph),
        "safe_z_home": _safe_z_home_payload(graph),
        "leds": [
            {
                "id": led.name, "pin": led.pin, "chain_count": led.chain_count,
                "color_order": led.color_order, "segments": [list(s) for s in led.segments],
                "initial": list(led.initial),
            }
            for led in graph.neopixels.values()
        ],
        "homing_override": _homing_override_payload(
            graph.homing_override,
            [str(a["id"]) for a in axes_records],
            sorted({derive_axis_letter(name).lower() for name in graph.steppers}),
        ),
        "output_pins": [_output_pin_payload(p) for p in graph.output_pins.values()],
        "input_pins": [_input_pin_payload(p) for p in graph.input_pins.values()],
        "tool_length_sensor": _tool_length_sensor_payload(graph.tool_length_sensor),
        "axes": axes_records,
        "joints": joint_records,
        "drivers": driver_records,
        "endstops": endstop_records,
        "tools": tool_records,
        "temperature_sensors": temperature_sensor_records,
        "fans": fan_records,
        "mcus": mcu_records,
        "duplicate_pin_overrides": sorted(
            graph.duplicate_pin_overrides | auto_duplicate_pin_overrides
        ),
    }

    model = _HardwareJsonModel.model_validate(payload)
    serialised = _model_to_dict(model)

    logger.info(
        "hardware.json v2: %d axes, %d joints, %d drivers, %d endstops, "
        "%d tools, %d temperature_sensors, %d fans",
        len(axes_records),
        len(joint_records),
        len(driver_records),
        len(endstop_records),
        len(tool_records),
        len(temperature_sensor_records),
        len(fan_records),
    )
    return serialised


def write_hardware_json(
    path: Path,
    graph: MachineConfigGraph,
    machine_name: str,
) -> None:
    """Write hardware.json to disk."""
    payload = build_hardware_json(graph, machine_name)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


__all__ = ["build_hardware_json", "write_hardware_json"]
