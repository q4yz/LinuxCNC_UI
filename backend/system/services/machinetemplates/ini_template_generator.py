"""``machine.ini`` renderer.

Unlike the earlier, fully-commented skeleton, this renders a
**live** INI: every section LinuxCNC needs to actually load a
configuration is populated with either a known-good default (lifted
from a real, working PrintNC machine — see
``machine_config/example/PrintNC-WEBGUI``) or a value derived from
the source profile's ``.cfg`` limits via :class:`AxisBuilder`. The
goal is "it compiles and LinuxCNC can start it" — not "it's a fully
tuned, ready-to-cut machine". Kinematics are assumed ``trivkins``
(see :mod:`.generator`); an axis can still drive more than one joint
(e.g. a dual-motor gantry axis), which is why ``coordinates=`` can
repeat a letter (``XYYZ``) and ``[KINS] JOINTS`` counts joints, not
axis letters.
"""

from __future__ import annotations

import math

from typing import Any, Dict, List, Sequence

from domain_file_services import paths
from mappers.machineconfig import heater_ini_section

from models.machineconfig.HardwareJsonModels import Ams, FilamentChange, IoStepperJson
from models.machineconfig.LinuxCNCModels import Axis

#: Documented defaults for PID fields no schema carries yet — see
#: `.agent/component/heater.md` § 1 (`pid_on_measurement` defaults to
#: true) and `HeaterHalMapper`'s own `_DEFAULT_MAX_POWER` (the same
#: 100% ceiling, so the HAL and INI sides agree even though neither
#: reads it from a real field today).
_DEFAULT_PID_PONM = 1
_DEFAULT_PID_CVMAX = 100.0

#: `[AXIS_Z] OFFSET_AV_RATIO` — the fraction of the axis's own
#: velocity/acceleration budget LinuxCNC's trajectory planner reserves
#: for *external offset* motion (`axis.z.eoffset-*`,
#: `PauseInspectWebguiMapper`). Undeclared (LinuxCNC's own default is
#: 0), the eoffset stage has zero motion budget and never actually
#: moves the axis no matter what `eoffset-counts` is set to — a
#: silent no-op, not an error, so nothing else catches it. Every
#: machine gets `PauseInspectWebguiMapper`'s Z eoffset wiring
#: unconditionally, so every machine's `[AXIS_Z]` needs this too, or
#: the feature is wired but inert. 0.2 is a conservative default
#: (verified against a real machine) — 20% of Z's own velocity/accel
#: ceiling reserved for the lift, leaving 80% for normal G-code motion.
_OFFSET_AV_RATIO = 0.2

#: ``[input_pin]`` edge subroutines, next to machine.ini (relative paths
#: in ``SUBROUTINE_PATH`` are resolved from the INI's folder).
SUBROUTINES_DIR = "subroutines"

#: PrintNC-WEBGUI's known-good ``[DISPLAY]`` block (see
#: ``machine_config/example/PrintNC-WEBGUI/Machine.ini``) — every
#: value here is a sane default for a bench mill/router, not
#: machine-specific, so it's safe to carry into every generated INI
#: verbatim. The commented ``#INTRO_GRAPHIC``/``#INTRO_TIME`` lines
#: are load-bearing as comments: LinuxCNC's ini parser apparently
#: expects to see those keywords present (even disabled) — the
#: reference file carries them the same way, drop them and keep it
#: working only by accident.
_DISPLAY_DEFAULTS = """\
[DISPLAY]
#DISPLAY = axis
DISPLAY = dummy
EDITOR = gedit
POSITION_OFFSET = RELATIVE
POSITION_FEEDBACK = ACTUAL
ARCDIVISION = 64
GRIDS = 10mm 20mm 50mm 100mm 1in 2in 5in 10in
MAX_FEED_OVERRIDE = 4
MIN_SPINDLE_OVERRIDE = 0.5
MAX_SPINDLE_OVERRIDE = 4
DEFAULT_LINEAR_VELOCITY = 50.00
MIN_LINEAR_VELOCITY = 0
MAX_LINEAR_VELOCITY = 100.00

#INTRO_GRAPHIC = linuxcnc.gif
#INTRO_TIME = 5
PROGRAM_PREFIX = {program_prefix}
INCREMENTS = 5mm 1mm .5mm .1mm .05mm .01mm .005mm

DEFAULT_SPINDLE_SPEED = 6000
"""


#: Path blending for every program and MDI line (RS274NGC_STARTUP_CODE):
#: G64 P = the most a corner may deviate from the programmed path (mm), Q =
#: collinear segments merged within (mm). Plain G64 (LinuxCNC's default)
#: rounds a corner as much as speed asks while the extrusion (A) stays the
#: same: a dense infill's U-turns got their plastic on a shorter path
#: (ridges the nozzle drags on, blobs at the walls).
#: 0.05 / 0.02: P0.02 was so tight that the joints between a curved wall's
#: short lines had almost no room to blend (half the nozzle's 0.1 mm
#: tolerance a slicer itself works with is still well under a line width).
PATH_TOLERANCE_MM = 0.05
PATH_MERGE_MM = 0.02
PATH_MODE = f"G64 P{PATH_TOLERANCE_MM:g} Q{PATH_MERGE_MM:g}"

#: LinuxCNC 2.9's arc blending ([TRAJ], src/emc/ini/initraj.cc).
#: OPTIMIZATION_DEPTH 200 (default 50): look ahead over more short moves;
#: GAP_CYCLES 1 (default 4): a blend leaves less of a short line unblended;
#: KINK_RATIO 0.5 (default 0.1): keeps curved-wall short segments from
#: dropping to ~20 % speed at every joint (bumps); safe on CoreXY now that
#: X/Y MAX_ACCELERATION is halved (accel_scale = 0.5) and TMC2209 switches
#: to SpreadCycle above homing speed.
ARC_BLEND = {
    "ARC_BLEND_ENABLE": "1",
    "ARC_BLEND_FALLBACK_ENABLE": "0",
    "ARC_BLEND_OPTIMIZATION_DEPTH": "200",
    "ARC_BLEND_GAP_CYCLES": "1",
    "ARC_BLEND_KINK_RATIO": "0.5",
}


LINEAR_AXES = frozenset("XYZUVW")


# @intent:INT-0079 Generate writes a machine folder (cfg copy, hardware.json, ini, hal) from a profile
def _traj_max_velocity(axes: List[Axis], corexy: bool = False) -> float:
    """``[TRAJ] MAX_LINEAR_VELOCITY``: the fastest linear axis (rotary
    A/B/C, e.g. an extruder, never sets the path speed), on CoreXY at
    most :func:`_corexy_path_cap`."""
    linear = [a.max_velocity for a in axes if a.letter.upper() in LINEAR_AXES and a.max_velocity > 0]
    if linear:
        cap = max(linear)
    else:
        others = [a.max_velocity for a in axes if a.max_velocity > 0]
        cap = max(others) if others else 40.0
    corexy_cap = _corexy_path_cap(axes) if corexy else None
    return min(cap, corexy_cap) if corexy_cap is not None else cap


# @intent:INT-0079 Generate writes a machine folder (cfg copy, hardware.json, ini, hal) from a profile
def _corexy_path_cap(axes: List[Axis]) -> float | None:
    """The fastest path a CoreXY's belt motors can follow (mm/s).

    A motor runs at X + Y (or X - Y): on a diagonal that is up to √2 times
    the head's speed, while LinuxCNC only checks the X and Y limits. So
    the path speed is capped at the slowest X / Y motor's step-rate speed
    over √2 — at 20 kHz and 80 steps/mm (250 mm/s per motor) a 45° line
    at 250 mm/s asked one motor for 354 mm/s, it fell behind and the
    layer shifted. ``None``: no motor cap known (not a Remora stepgen)."""
    caps = [
        joint.motor_max_velocity
        for axis in axes
        if axis.letter.upper() in ("X", "Y")
        for joint in axis.joints
        if joint.motor_max_velocity
    ]
    return min(caps) / math.sqrt(2) if caps else None


# @intent:INT-0079 Generate writes a machine folder (cfg copy, hardware.json, ini, hal) from a profile
def _fmt(value: float) -> str:
    """Format a float without noisy trailing precision (``100.0``, not
    ``100.00000001`` or a bare ``100``)."""
    text = f"{float(value):.4f}".rstrip("0").rstrip(".")
    return text if "." in text else f"{text}.0"


# @intent:INT-0079 Generate writes a machine folder (cfg copy, hardware.json, ini, hal) from a profile
def _posix(path) -> str:
    return str(path).replace("\\", "/")


# @intent:INT-0079 Generate writes a machine folder (cfg copy, hardware.json, ini, hal) from a profile
def _coordinates(axes: List[Axis]) -> str:
    """``trivkins coordinates=`` string — one letter per joint, so a
    dual-motor axis repeats its letter (e.g. ``XYYZ``)."""
    return "".join(axis.letter * max(len(axis.joints), 1) for axis in axes)


# @intent:INT-0079 Generate writes a machine folder (cfg copy, hardware.json, ini, hal) from a profile
def _joint_count(axes: List[Axis]) -> int:
    return sum(max(len(axis.joints), 1) for axis in axes)


# @intent:INT-0079 Generate writes a machine folder (cfg copy, hardware.json, ini, hal) from a profile
def _render_axis_section(axis: Axis, accel_scale: float = 1.0) -> List[str]:
    """``accel_scale``: CoreXY X / Y (0.5) — a belt motor sees up to
    ``a_X + a_Y``, so halving the Cartesian axis acceleration keeps each
    motor within the configured ``max_accel``."""
    lines = [
        f"[AXIS_{axis.letter}]",
        f"MAX_VELOCITY = {_fmt(axis.max_velocity)}",
        f"MAX_ACCELERATION = {_fmt(axis.max_acceleration * accel_scale)}",
        f"MIN_LIMIT = {_fmt(axis.min_limit)}",
        f"MAX_LIMIT = {_fmt(axis.max_limit)}",
    ]
    if axis.letter == "Z":
        # See _OFFSET_AV_RATIO docstring — required for
        # PauseInspectWebguiMapper's Z eoffset wiring to actually move
        # the axis, not just this axis's own envelope.
        lines.append(f"OFFSET_AV_RATIO = {_fmt(_OFFSET_AV_RATIO)}")
    lines.append("")
    return lines


# @intent:INT-0079 Generate writes a machine folder (cfg copy, hardware.json, ini, hal) from a profile
def _render_joint_section(joint, accel_scale: float = 1.0, motor_accel_factor: float = 1.0) -> List[str]:
    """``accel_scale``: CoreXY X / Y (0.5) so ``a_X + a_Y <= max_accel``.
    ``motor_accel_factor``: CoreXY X / Y (2.0) — ``STEPGEN_MAXACCEL`` is the
    Remora step generator's per-motor limit, which still sees up to
    ``2 * (MAX_ACCELERATION)`` (= ``1.1 * max_accel`` with headroom)."""
    return [
        f"[JOINT_{joint.joint_number}]",
        f"TYPE = {joint.type}",
        f"HOME = {_fmt(joint.home_position)}",
        f"MIN_LIMIT = {_fmt(joint.min_limit)}",
        f"MAX_LIMIT = {_fmt(joint.max_limit)}",
        f"MAX_VELOCITY = {_fmt(joint.max_velocity)}",
        f"MAX_ACCELERATION = {_fmt(joint.max_acceleration * accel_scale)}",
        f"STEPGEN_MAXACCEL = {_fmt(joint.stepgen_maxaccel * accel_scale * motor_accel_factor)}",
        f"SCALE = {_fmt(joint.scale)}",
        f"FERROR = {_fmt(joint.ferror)}",
        f"MIN_FERROR = {_fmt(joint.min_ferror)}",
        f"HOME_OFFSET = {_fmt(joint.home_offset)}",
        f"HOME_SEARCH_VEL = {_fmt(joint.home_search_vel)}",
        f"HOME_LATCH_VEL = {_fmt(joint.home_latch_vel)}",
        "HOME_USE_INDEX = NO",
        f"HOME_SEQUENCE = {int(joint.home_sequence)}",
        "",
    ]


# @intent:INT-0079 Generate writes a machine folder (cfg copy, hardware.json, ini, hal) from a profile
def _render_heater_section(tool: Dict[str, Any]) -> List[str]:
    """A `[<SECTION>]PID_*` block for one PID-controlled heater.

    `HeaterHalMapper` (`services/halcompiler`) writes `setp
    PID-<id>.KP [<SECTION>]PID_KP` etc. into `machine.hal` for every
    PID heater — those are ini-var *references*, not values, so
    without this section they resolve to nothing and every gain is
    silently 0. `heater_ini_section` is the single shared naming
    function both sides use, so the two can never name the section
    differently. A `watermark` heater has no ini-var references at
    all (`HeaterHalMapper._watermark_loop` uses literals throughout)
    and gets no section here.
    """
    section = heater_ini_section(str(tool["id"]))
    # PID_SPMIN stays 0: `min_temp` is a sensor-fault limit (Klipper), not a
    # set point floor. As SPmin it would lift a target of 0 to min_temp, and
    # the PIDcontroller only switches a heater fully off at a set point of 0.
    max_temp = tool.get("max_temp")
    return [
        f"[{section}]",
        f"PID_PONM = {_DEFAULT_PID_PONM}",
        "PID_DIR = 0",
        f"PID_KP = {_fmt(tool.get('pid_kp') or 0.0)}",
        f"PID_KI = {_fmt(tool.get('pid_ki') or 0.0)}",
        f"PID_KD = {_fmt(tool.get('pid_kd') or 0.0)}",
        "PID_SPMIN = 0.0",
        f"PID_SPMAX = {_fmt(max_temp if max_temp is not None else 0.0)}",
        "PID_CVMIN = 0.0",
        # Klipper's max_power (0.0-1.0) as the PID's 0-100 % ceiling.
        f"PID_CVMAX = {_fmt(_DEFAULT_PID_CVMAX * float(tool.get('max_power') or 1.0))}",
        "",
    ]


# @intent:INT-0079 Generate writes a machine folder (cfg copy, hardware.json, ini, hal) from a profile
def _ui_home(axes: List[Axis]) -> List[str]:
    """``X = <HOME>`` ... for X, Y, Z: the first joint's ``HOME`` (0 for
    an axis the machine does not have) — read by ``g28.ngc``."""
    by_letter = {a.letter.upper(): a for a in axes}
    lines = []
    for letter in "XYZ":
        axis = by_letter.get(letter)
        home = axis.joints[0].home_position if axis and axis.joints else 0.0
        lines.append(f"{letter} = {_fmt(home)}")
    return lines


#: [ams] values the tool change's NGC reads.
_AMS_NGC_KEYS = (
    "bowden_length", "feed_speed", "retract_speed", "approach_length", "approach_speed", "unload_length",
    "park_x", "park_y", "z_lift", "cutter_start_x", "cutter_start_y", "cutter_end_x", "cutter_end_y",
    "cutter_speed", "cut_retract", "sensor_to_nozzle", "load_speed", "purge_length", "purge_speed", "timeout",
)


# @intent:INT-0079 Generate writes a machine folder (cfg copy, hardware.json, ini, hal) from a profile
def _ams_section(ams: Ams) -> List[str]:
    """``[AMS]`` for ``ams_change.ngc`` / ``ams_load.ngc`` / ``ams_unload.ngc``:
    positions, lengths, speeds, slot count and cutter flag."""
    values = ams.model_dump()
    return [
        "[AMS]",
        *(f"{k.upper()} = {_fmt(values[k])}" for k in _AMS_NGC_KEYS),
        f"CUTTER = {1 if ams.cutter else 0}",
        f"SLOTS = {ams.slot_count}",
        "",
    ]


# @intent:INT-0079 Generate writes a machine folder (cfg copy, hardware.json, ini, hal) from a profile
def render_ini_template(
    machine_name: str,
    axes: List[Axis],
    tools: List[Dict[str, Any]] | None = None,
    mdi_commands: List[str] | None = None,
    corexy: bool = False,
    homing_override: bool = False,
    remaps: List[str] | None = None,
    filament_change: FilamentChange | None = None,
    ams: Ams | None = None,
    io_steppers: Sequence[IoStepperJson] = (),
    shaper_types: Dict[str, int] | None = None,
    base_thread: bool = False,
) -> str:
    """Render a live, loadable ``machine.ini``.

    Args:
        machine_name: Machine name (the source ``.cfg`` file stem) —
            written into ``[EMC] MACHINE`` and used as the ``.cft``
            profile reference.
        axes: The axis/joint list from
            ``AxisBuilder(graph, policy=AxisMappingPolicy.SPLIT_INTO_MULTIPLE_JOINTS).build()``
            — one joint per declared stepper, so a multi-motor axis
            (dual-Y gantry) renders every joint.
        tools: The ``hardware.json`` ``tools[]`` list (raw dicts,
            ``build_hardware_json``'s own output — the same shape
            ``HeaterHalMapper`` consumes). Every ``extruder`` /
            ``heated_bed`` tool with ``control: "pid"`` (the default)
            gets a matching ``[<SECTION>]PID_*`` block; ``None`` or a
            tool-less profile renders none, same as before this
            parameter existed.
        mdi_commands: ``[HALUI] MDI_COMMAND`` lines, in
            ``halui.mdi-command-NN`` order (an ``[input_pin]``'s edges,
            ``InputPinHalMapper.mdi_commands``); their subroutines live in
            the config's ``subroutines/`` folder.
        corexy: CoreXY kinematics instead of ``trivkins``.
        homing_override: The machine homes with a ``[homing_override]``
            routine — ``[TRAJ] NO_FORCE_HOMING = 1`` so the routine's
            moves run before every joint is homed.
        remaps: ``[RS274NGC] REMAP=`` lines. Never M100-M199: LinuxCNC
            ignores those (user M-code programs; the Marlin codes are
            files in ``machine_config/m_codes/``, ``marlin_mcodes``).
    """
    from .marlin_mcodes import USER_MCODE_REMAP

    ignored = [line for line in remaps or [] if USER_MCODE_REMAP.match(line)]
    if ignored:
        raise ValueError(f"LinuxCNC ignores a REMAP of M100-M199 (user M-codes): {ignored}")
    tools = tools or []
    mdi_commands = mdi_commands or []
    joint_count = _joint_count(axes)
    coordinates = _coordinates(axes) or "X"

    # [TRAJ] MAX_LINEAR_VELOCITY caps the tool's speed along the path.
    # LinuxCNC already holds every axis to its own [AXIS_*] MAX_VELOCITY
    # (a move's speed is planned from the axes it uses), so the cap is
    # the fastest linear axis. The slowest one (Z, usually) used to cap
    # every X/Y move at Z's speed. On CoreXY the belt motors cap it too
    # (_corexy_path_cap).
    traj_max_velocity = _traj_max_velocity(axes, corexy)
    traj_default_velocity = min(traj_max_velocity, max(traj_max_velocity * 0.1, 1.0))

    lines: List[str] = [
        "# machine.ini - generated by the LinuxCNC_UI machine templates",
        f"# Machine: {machine_name}",
        "#",
        "# This INI is meant to load and run in LinuxCNC (trivkins), not to",
        "# be a fully tuned, ready-to-cut machine. HAL wiring in machine.hal",
        "# still needs the operator's own pin assignments.",
        "",
        "[EMC]",
        f"MACHINE = {machine_name}",
        "DEBUG = 0",
        "VERSION = 1.1",
        "",
        _DISPLAY_DEFAULTS.format(program_prefix=_posix(paths.NC_FILES_DIR) + "/").rstrip("\n"),
        "",
        "[KINS]",
        f"JOINTS = {joint_count}",
        f"KINEMATICS = trivkins coordinates={coordinates}",
        "",
        "[TASK]",
        "TASK = milltask",
        "CYCLE_TIME = 0.010",
        "",
        "[RS274NGC]",
        "PARAMETER_FILE = linuxcnc.var",
        f"RS274NGC_STARTUP_CODE = {PATH_MODE}",
        f"USER_M_PATH = {_posix(paths.M_CODES_DIR)}",
        # ``o<name> call`` (macros / probing cycles) looks subroutines up
        # here; m_codes/ holds g28.ngc (and the Marlin user M-codes).
        f"SUBROUTINE_PATH = {_posix(paths.MACROS_DIR)}:{_posix(paths.M_CODES_DIR)}"
        + (f":{SUBROUTINES_DIR}" if mdi_commands else ""),
        # after every abort (m_codes/on_abort.ngc): the velocity extrusion
        # ratio back to 0 (core.velocity_extrusion)
        "ON_ABORT_COMMAND = O <on_abort> call",
        *(remaps or []),
        "",
        # Home positions in machine coordinates, for m_codes/g28.ngc (a
        # slicer's G28 inside a program: a move there, not a home).
        "[UI_HOME]",
        *_ui_home(axes),
        "",
        # Fixed motion I/O channel map (num_dio=16 num_aio=16).
        *__import__("core.motion_io", fromlist=["ini_lines"]).ini_lines(),
        # M600 (m_codes/m600.ngc reads these; REMAP=M600 above).
        *(["[FILAMENT_CHANGE]", *(f"{k.upper()} = {_fmt(v)}" for k, v in filament_change.model_dump().items()), ""]
          if filament_change else []),
        # M640 P<slot> (m_codes/ams_change.ngc reads these).
        *(_ams_section(ams) if ams else []),
        # The motor numbers for o<io_move*>: #<_ini[IO_STEPPER]REWIND>.
        *(["[IO_STEPPER]", *(f"{m.id.upper()} = {m.motor_id}" for m in io_steppers), ""] if io_steppers else []),
        "[EMCMOT]",
        "EMCMOT = motmod",
        "COMM_TIMEOUT = 30.0",
        *(["BASE_PERIOD = 100000"] if base_thread else []),
        "SERVO_PERIOD = 1000000",
        "",
        "[HAL]",
        "HALFILE = machine.hal",
        # The operator's own HAL, never regenerated: after machine.hal
        # (its signals exist), before custom.hal (webgui_connections.hal
        # may read a pin a component loaded here creates).
        "HALFILE = user.hal",
        "HALFILE = custom.hal",
        "POSTGUI_HALFILE = postgui_call_list.hal",
        "HALUI = halui",
        "",
        *(["[HALUI]", *mdi_commands, ""] if mdi_commands else []),
        "[TRAJ]",
        f"COORDINATES = {coordinates}",
        "LINEAR_UNITS = mm",
        "ANGULAR_UNITS = degree",
        f"DEFAULT_LINEAR_VELOCITY = {_fmt(traj_default_velocity)}",
        f"MAX_LINEAR_VELOCITY = {_fmt(traj_max_velocity)}",
        *(f"{key} = {value}" for key, value in ARC_BLEND.items()),
        # [homing_override]: the routine moves before every joint is
        # homed (e.g. lift Z clear), which LinuxCNC refuses otherwise.
        # The UI still refuses to start a program until all are homed.
        *(["NO_FORCE_HOMING = 1"] if homing_override else []),
        "",
        "[EMCIO]",
        "EMCIO = io",
        "CYCLE_TIME = 0.100",
        "TOOL_TABLE = tool.tbl",
        "",
    ]

    for axis in axes:
        is_corexy_xy = corexy and axis.letter in ("X", "Y")
        accel_scale = 0.5 if is_corexy_xy else 1.0
        factor = 2.0 if is_corexy_xy else 1.0
        lines.extend(_render_axis_section(axis, accel_scale))
        for joint in axis.joints:
            lines.extend(_render_joint_section(joint, accel_scale, factor))

    for tool in tools:
        if not isinstance(tool, dict) or tool.get("type") not in ("extruder", "heated_bed"):
            continue
        if (tool.get("control") or "pid") != "pid":
            continue
        lines.extend(_render_heater_section(tool))

    if shaper_types:
        # jointshape's shaper-type per axis (machine.hal reads it from here,
        # so calibration.ini can override it); zv 1, mzv 2, zvd 3, ei 4
        lines.extend(["[INPUT_SHAPER]", f"TYPE_X = {shaper_types['x']}", f"TYPE_Y = {shaper_types['y']}", ""])

    return "\n".join(lines).rstrip("\n") + "\n"


__all__ = ["render_ini_template"]
