"""Steppers, drivers, endstops, joint numbering, synthetic extruder joints, and axes assembly."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from models.machineconfig import Extruder, MachineConfigGraph

from .AxisBuilder import AxisBuilder
from .hwjson_ids import _driver_id, _endstop_id, _fmt_float, _heater_id, _stepper_id
from .parser.naming import split_pin


@dataclass
class MotionAssembly:
    """Compiled motion entities (axes, joints, drivers, endstops) and numbering cursor."""

    axes: list[dict[str, Any]]
    joints: list[dict[str, Any]]
    drivers: list[dict[str, Any]]
    endstops: list[dict[str, Any]]
    next_joint_number: int
    limits_by_letter: dict[str, tuple[float | None, float | None]]


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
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


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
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


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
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


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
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


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _resolve_endstops(
    graph: MachineConfigGraph,
    axis_state: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Run inline endstop and ``[endstop_switch]`` override passes."""
    endstop_records: list[dict[str, Any]] = []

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

    return endstop_records, joint_endstop_id_by_key


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _assign_joint_numbers(
    graph: MachineConfigGraph,
    letters_in_order: list[str],
    joint_records: list[dict[str, Any]],
    joint_id_by_letter: dict[str, str],
) -> tuple[dict[str, int], int]:
    """Stamp ``joint_number`` on stepper joints in canonical axis order."""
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
    return joint_number_by_letter, joint_number


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def build_stepper_motion(graph: MachineConfigGraph) -> MotionAssembly:
    """Assemble stepper-derived axes, joints, drivers, and endstops."""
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

    endstop_records, joint_endstop_id_by_key = _resolve_endstops(graph, axis_state)

    # Stamp each joint record with its OWN endstop reference — see
    # ``joint_endstop_id_by_key`` above. A joint whose stepper declared
    # no endstop of its own (the common case: only the axis's primary
    # stepper carries a switch) simply gets ``None``, same as before
    # this field existed.
    for record, (letter, _stepper) in zip(joint_records, graph.steppers.items()):
        record["endstop"] = joint_endstop_id_by_key.get(letter)

    joint_number_by_letter, next_joint_number = _assign_joint_numbers(
        graph, letters_in_order, joint_records, joint_id_by_letter
    )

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

    return MotionAssembly(
        axes=axes_records,
        joints=joint_records,
        drivers=driver_records,
        endstops=endstop_records,
        next_joint_number=next_joint_number,
        limits_by_letter=limits_by_letter,
    )


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def append_extruder_motion(
    graph: MachineConfigGraph,
    motion: MotionAssembly,
    tool_records: list[dict[str, Any]],
) -> None:
    """Synthesise extruder joints, optional TMC2209 drivers, and the ``a`` axis."""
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
    joint_number = motion.next_joint_number
    extruder_joint_records: list[dict[str, Any]] = []
    for tool in tool_records:
        if tool.get("type") != "extruder":
            continue
        # Find the matching Extruder object on the graph by tool id.
        extruder_obj = None
        section = ""
        for section_key, h in graph.heaters.items():
            if not isinstance(h, Extruder):
                continue
            if _heater_id(section_key) == tool["id"]:
                extruder_obj = h
                section = section_key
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
            motion.drivers.append(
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

    motion.joints.extend(extruder_joint_records)
    motion.next_joint_number = joint_number

    # Now that all joint records (steppers + synthesised extruders)
    # exist, create the extruder axis (canonical letter ``a``) and
    # append it to ``axes_records``. The earlier stepper-only loop
    # skipped letters with no steppers — the synthesised extruder
    # axis was deliberately excluded there because it would have
    # an empty ``joint_numbers`` list. We build it here from the
    # freshly-stamped extruder joint numbers.
    if extruder_joint_records:
        extruder_joint_numbers = [r["joint_number"] for r in extruder_joint_records]
        motion.axes.append(
            _axis_payload(
                "a",
                extruder_joint_numbers,
                None,
                None,
                None,
                None,
                *motion.limits_by_letter.get("a", (None, None)),
            )
        )
