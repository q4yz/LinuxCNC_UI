"""Build LinuxCNC :class:`Axis` / :class:`Joint` objects from a parsed Klipper graph.

The builder is the bridge between the input-side
:class:`~..models.KlipperModels.MachineConfigGraph` and the
output-side :class:`~..models.LinuxCNCModels.Axis` /
:class:`~..models.LinuxCNCModels.Joint` model. It enforces no
strict 1:1 axis-to-joint mapping; a single Klipper axis letter may
end up with multiple joints (dual-motor Y) or vice versa if a
future Klipper profile ever needs that.

Why a builder rather than direct conversion?

* The mapping policy lives in *one* place. The renderer never has
  to know whether ``stepper_y`` + ``stepper_y1`` is one axis or two.
* Adding a future Klipper construct (rotational axes, a second
  Z stepper, kinematic switches) is a builder change, not a
  renderer change.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Callable

from mappers.machineconfig import PinStringMapper
from models.machineconfig import (
    AXIS_ORDER,
    Axis,
    Joint,
    MachineConfigGraph,
    Stepper,
)

logger = logging.getLogger("backend.services.machineconfig.axis_builder")

# Standard 1.8° stepper motors have 200 full steps per revolution —
# the fallback when the profile doesn't say. A 0.9° motor is 400, and
# a profile that declares ``full_steps_per_rotation`` overrides this.
# ``rotation_distance`` from Klipper (mm / full revolution) becomes
# LinuxCNC ``SCALE`` (steps / unit) via:
#
#     SCALE = (microsteps * full_steps_per_rotation * gear_ratio) / rotation_distance
#
# ``gear_ratio`` (Klipper: ``50:17``, motor turns per output turn) is 1
# without gearing; ``rotation_distance`` is then per output turn.
FULL_STEPS_PER_REVOLUTION = 200

#: ``HOME_SEQUENCE`` phase per axis letter — LinuxCNC homes phases in
#: increasing order (by absolute value), joints sharing one phase move
#: together. Verified against a real, working PrintNC machine.ini/
#: machine.hal pair: Z homes alone first (phase 1, clears the tool
#: from the work), Y homes second (phase 2, both gantry joints
#: simultaneously — see :meth:`_negate_gantry_home_sequences` for the
#: negative sign), X homes last (phase 3, alone — the same reference
#: machine has X and Z sharing one physical switch, and homes them in
#: separate phases with no other special handling: no
#: ``HOME_IS_SHARED``, just each axis fully retracting off the switch
#: before the next phase starts — see
#: :meth:`_home_position_with_backoff`). Deliberately just these three fixed
#: phases, not one per axis — a machine that needs a different order
#: does it with a homing macro instead; the compiler only owns this
#: one verified, common case. Counting starts at 1, never 0: a gantry
#: axis is marked by a negative phase, and 0 has no negative — a
#: dual-motor Z on phase 0 would home its joints unsynchronised. An
#: axis letter not listed here (e.g. the extruder's synthetic "A")
#: shares Z's first phase, as before.
_HOME_SEQUENCE_BY_AXIS: dict[str, int] = {"Z": 1, "Y": 2, "X": 3}
#: The extruder's following-error allowance (mm, FERROR / MIN_FERROR):
#: wider than a positioning axis's 2 / 1 — filament is not a position, and
#: a false trip ends the print.
EXTRUDER_FERROR = 5.0
EXTRUDER_MIN_FERROR = 2.0
#: Highest step rate (steps/s) of a Remora step generator: a CAN node's
#: (Remora-m8p CAN_PROTOCOL.md: 40 kHz base thread, at most 20 kHz) and a
#: remora-spi board's (its base thread, PRU_base_freq; 40 kHz by default).
NODE_MAX_STEP_RATE = 20_000.0
REMORA_DEFAULT_BASE_FREQ = 40_000.0
#: The extruder joint plans at most this share of that step rate: room for
#: pressure advance (extruder.comp max-velocity) and the stepgen's own loop.
STEP_RATE_MARGIN = 0.9
#: An extruder's travel (`.agent/component/exturder.md` § 3): filament
#: is continuous, there is nothing to hit.
EXTRUDER_MIN_LIMIT = -9999.0
EXTRUDER_MAX_LIMIT = 999999999.0
_FIRST_HOME_SEQUENCE = 1

#: How far ``HOME`` (the final resting position after homing) pulls
#: back off ``HOME_OFFSET`` (the switch's own coordinate) — see
#: :meth:`AxisBuilder._home_position_with_backoff`. 5mm matches the
#: real, working PrintNC machine.ini this was verified against.
_HOME_BACKOFF_MM = 5.0


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _get_float(stepper: Stepper, name: str, default: float) -> float:
    """Read an optional float field off a :class:`Stepper`.

    The Klipper schema today doesn't accept ``position_min`` /
    ``homing_speed`` as stepper-level keywords, so they aren't on
    every :class:`Stepper` instance. ``getattr`` with a default
    keeps the builder forward-compatible when those fields land.
    """

    raw = getattr(stepper, name, None)
    if raw is None:
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


# --------------------------------------------------------------------- #
# Scale helper                                                           #
# --------------------------------------------------------------------- #


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def stepgen_scale(stepper: Stepper) -> float:
    """LinuxCNC ``SCALE`` (steps / unit) from a Klipper stepper.

    Returns 0.0 when the inputs are missing — the caller is
    expected to surface that as a validation error before reaching
    the renderer.
    """
    if stepper.rotation_distance in (None, 0) or stepper.microsteps is None:
        return 0.0
    full_steps = getattr(stepper, "full_steps_per_rotation", None) or FULL_STEPS_PER_REVOLUTION
    gear_ratio = getattr(stepper, "gear_ratio", None) or 1.0
    return (stepper.microsteps * full_steps * gear_ratio) / stepper.rotation_distance


# --------------------------------------------------------------------- #
# Axis mapping policy                                                    #
# --------------------------------------------------------------------- #


@dataclass(slots=True)
class AxisMappingPolicy:
    """How multiple Klipper steppers on one axis map to joints.

    The default :data:`MERGE_INTO_SINGLE_JOINT` policy collapses
    ``stepper_y`` + ``stepper_y1`` into one joint because the
    current LinuxCNC HAL template has no per-joint dual-motor
    wiring. The other strategies are forward-compatible — the
    renderer emits one ``[JOINT_N]`` per joint regardless.
    """

    MERGE_INTO_SINGLE_JOINT = "merge"
    SPLIT_INTO_MULTIPLE_JOINTS = "split"
    FIRST_WINS = "first"


class AxisBuilder:
    """Build the LinuxCNC axis / joint list from a parsed graph.

    Parameters
    ----------
    graph:
        Parsed Klipper profile.
    policy:
        How to handle multiple steppers on one axis. Default is
        :data:`AxisMappingPolicy.MERGE_INTO_SINGLE_JOINT`.
    joint_number_allocator:
        Callable that returns the next joint number; defaults to
        a sequential counter starting at 0.
    """

    def __init__(
        self,
        graph: MachineConfigGraph,
        policy: str = AxisMappingPolicy.MERGE_INTO_SINGLE_JOINT,
        joint_number_allocator: Callable[[], int] | None = None,
    ) -> None:
        self.graph = graph
        self.policy = policy
        self._next_joint = joint_number_allocator or self._sequential_allocator()
        # the default numbering is canonical, see ``_number_joints_canonically``
        self._canonical_numbers = joint_number_allocator is None
        # Cache for axis-by-letter so ``build_axis`` is idempotent
        # within one ``build`` call.
        self._axes: dict[str, Axis] = {}

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    def _sequential_allocator(self) -> Callable[[], int]:
        counter = {"n": 0}

        # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
        def alloc() -> int:
            n = counter["n"]
            counter["n"] += 1
            return n

        return alloc

    # ----- Public API ----------------------------------------------- #

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    def build(self) -> list[Axis]:
        """Return the axes in canonical LinuxCNC order (X, Y, Z, ...)."""
        from models.machineconfig import Extruder

        for stepper in self.graph.steppers.values():
            self._add_stepper(stepper)

        # The extruder is its own axis (``A``) even though it lives
        # under ``graph.heaters`` rather than ``graph.steppers``. We
        # synthesise an axis per :class:`Extruder` so the config_txt
        # generator can emit a Joint-N stepgen for the extruder.
        for heater in self.graph.heaters.values():
            if isinstance(heater, Extruder):
                self._axes.setdefault("A", Axis(
                    letter="A",
                    joints=[],
                ))
                # Must continue the SAME global sequence every other
                # joint uses (`self._next_joint()`), not restart from
                # the A axis's own local joint count. A machine with
                # X/Y/Z already claiming 0/1/2 previously got an
                # extruder joint ALSO numbered 0 — a real collision:
                # two different joints both wired as `[JOINT_0]` /
                # `remora.joint.0.*`.
                joint = self._make_extruder_joint(heater, self._next_joint())
                self._axes["A"].joints.append(joint)
                # Without this [AXIS_A] kept MAX_VELOCITY = 0 and a 0..0
                # travel: G-code could never move the extruder.
                self._apply_axis_envelope_from_joint(self._axes["A"], joint)

        ordered: list[Axis] = []
        for letter in AXIS_ORDER:
            if letter in self._axes:
                ordered.append(self._axes[letter])
        # Any unmapped letters (future A/B/C) trail in alphabetical
        # order so the renderer never silently drops them.
        for letter, axis in self._axes.items():
            if letter not in AXIS_ORDER and axis not in ordered:
                ordered.append(axis)

        if self._canonical_numbers:
            self._number_joints_canonically(ordered)
        if getattr(self.graph, "z_virtual_endstop", False):
            self._home_z_on_probe(ordered)
        self._negate_gantry_home_sequences(ordered)
        return ordered

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    @staticmethod
    def _number_joints_canonically(axes: list[Axis]) -> None:
        """Joint numbers in canonical order — every X joint, then Y, Z,
        the extruder axis A — in declaration order within an axis: the
        rule ``hardware_json_generator`` stamps on ``hardware.json``,
        which the HAL (``remora.joint.N``, the CoreXY motors) uses.

        The allocator numbered them in the order the ``[stepper_*]``
        sections are written: a profile with ``[stepper_y]`` before
        ``[stepper_x]`` got ``[JOINT_0]`` with stepper_y's SCALE,
        limits, homing and FERROR while ``remora.joint.0`` is
        stepper_x's motor — invisible until the two differ (CoreXY with
        16 and 8 microsteps moved wrong)."""
        n = 0
        for axis in axes:
            for joint in axis.joints:
                joint.joint_number = n
                n += 1

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    def _home_z_on_probe(self, axes: list[Axis]) -> None:
        """Z on the probe (``probe:z_virtual_endstop``): LinuxCNC's own
        homing with the probe as the Z home switch (``ProbeHalMapper``
        keeps it off ``motion.probe-input`` outside probing moves). Search towards
        the switch at ``homing_speed``, latch from the same side at
        ``second_homing_speed``; the switch is ``position_endstop``
        (HOME_OFFSET), after homing Z moves ``homing_retract_dist`` away
        from the bed (HOME) so the nozzle does not stay on it. LinuxCNC's
        homing ignores the soft limits, a G38.2 search from an unhomed Z
        does not."""
        stepper_z = self.graph.steppers.get("z")
        endstop = float(getattr(stepper_z, "position_endstop", None) or 0.0)
        speed = float(getattr(stepper_z, "homing_speed", None) or 5.0)
        second = float(getattr(stepper_z, "second_homing_speed", None) or speed / 2.0)
        retract_raw = getattr(stepper_z, "homing_retract_dist", None)
        retract = float(retract_raw) if retract_raw is not None else 5.0
        low = float(getattr(stepper_z, "position_min", None) or 0.0)
        high = float(getattr(stepper_z, "position_max", None) or 0.0)
        # The switch is at the bed end of the travel: search towards it.
        towards = -1.0 if high <= low or endstop <= (low + high) / 2.0 else 1.0
        home = endstop - towards * retract
        if high > low:
            home = min(max(home, low), high)
        for axis in axes:
            if axis.letter.upper() != "Z":
                continue
            for joint in axis.joints:
                joint.home_search_vel = towards * speed
                joint.home_latch_vel = towards * second
                joint.home_offset = endstop
                joint.home_position = home

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    @staticmethod
    def _negate_gantry_home_sequences(axes: list[Axis]) -> None:
        """A multi-joint (gantry) axis's ``HOME_SEQUENCE`` must be
        negative on every one of its joints — the sign, not the
        number, is what tells LinuxCNC's homing state machine "these
        joints home together and latch independently to square the
        gantry" rather than just "these happen to share a phase".
        Every joint of the axis gets the same negative number (phases
        start at 1, so it is never the sign-less 0). A single-joint
        axis is never touched (stays positive)."""
        for axis in axes:
            if len(axis.joints) <= 1:
                continue
            for joint in axis.joints:
                joint.home_sequence = -abs(joint.home_sequence)

    # ----- Internals ------------------------------------------------ #

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    def _add_stepper(self, stepper: Stepper) -> None:
        letter = stepper.axis.upper()
        axis = self._axes.get(letter) or self._new_axis(letter, stepper)

        if self.policy == AxisMappingPolicy.MERGE_INTO_SINGLE_JOINT:
            self._merge_into_axis(axis, stepper)
        elif self.policy == AxisMappingPolicy.SPLIT_INTO_MULTIPLE_JOINTS:
            self._append_joint(axis, stepper)
        elif self.policy == AxisMappingPolicy.FIRST_WINS:
            if not axis.joints:
                self._append_joint(axis, stepper)
        else:
            raise ValueError(f"Unknown axis mapping policy: {self.policy}")

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    def _new_axis(self, letter: str, stepper: Stepper) -> Axis:
        # This initial value is immediately overwritten by
        # ``_apply_axis_envelope_from_joint`` once the first joint is
        # built (both call sites run it right after ``_new_axis``) —
        # kept letter-aware anyway so the two never silently disagree
        # in some future path that skips that call.
        axis = Axis(
            letter=letter,
            max_velocity=self._printer_z_velocity() if letter == "Z" else self._printer_velocity(),
            max_acceleration=self._printer_z_accel() if letter == "Z" else self._printer_accel(),
            min_limit=_get_float(stepper, "position_min", 0.0),
            max_limit=_get_float(stepper, "position_max", 0.0),
        )
        if letter == "Z":
            axis.offset_av_ratio = 0.2
        self._axes[letter] = axis
        return axis

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    def _merge_into_axis(self, axis: Axis, stepper: Stepper) -> None:
        """Replace any existing joint on ``axis`` with this stepper.

        The merge policy keeps ``stepper_y`` and ``stepper_y1``
        indistinguishable downstream — the renderer sees one joint.
        """
        joint = self._make_joint(stepper, axis.letter, joint_number=self._next_joint())
        axis.joints = [joint]
        self._apply_axis_envelope_from_joint(axis, joint)

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    def _append_joint(self, axis: Axis, stepper: Stepper) -> None:
        # A second (and later) stepper on a SPLIT axis is a gantry
        # motor sharing the first joint's rail — Klipper convention is
        # that only the primary stepper (``stepper_y``) declares
        # ``position_min``/``position_max``/``position_endstop``/
        # ``homing_speed``; ``stepper_y1`` etc. only carry pin/motor
        # fields. Without a fallback, ``_make_joint`` would silently
        # default those to 0 for every joint after the first.
        joint = self._make_joint(
            stepper, axis.letter, joint_number=self._next_joint(), fallback=axis.primary_joint
        )
        axis.joints.append(joint)
        if len(axis.joints) == 1:
            self._apply_axis_envelope_from_joint(axis, joint)

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    def _make_joint(
        self, stepper: Stepper, letter: str, joint_number: int, fallback: Joint | None = None
    ) -> Joint:
        fallback_min = fallback.min_limit if fallback else 0.0
        fallback_max = fallback.max_limit if fallback else 0.0
        # NOTE: falls back to the primary joint's HOME_OFFSET (the raw
        # switch coordinate), not its HOME (which already has the
        # backoff below applied) — otherwise a secondary joint that
        # inherits this would have the backoff compounded a second
        # time on top of an already-backed-off value.
        fallback_home = fallback.home_offset if fallback else 0.0
        fallback_search_vel = fallback.home_search_vel if fallback else 0.0
        fallback_latch_vel = fallback.home_latch_vel if fallback else 0.0

        min_limit = _get_float(stepper, "position_min", fallback_min)
        max_limit = _get_float(stepper, "position_max", fallback_max)
        # Magnitude only — the direction is decided below from which end
        # of travel the switch sits at (a fallback value may already be signed).
        homing_speed = abs(_get_float(stepper, "homing_speed", fallback_search_vel))
        # Klipper's slower second approach: LinuxCNC's latch.
        latch_speed = abs(_get_float(stepper, "second_homing_speed", fallback_latch_vel)) or homing_speed
        position_endstop = (
            float(stepper.position_endstop)
            if stepper.position_endstop is not None
            else fallback_home
        )
        # Z gets its own printer-level fallback (`max_z_velocity`/
        # `max_z_accel`, or the Z-specific default) — never X/Y's —
        # when the stepper itself doesn't declare a velocity/accel.
        default_velocity = self._printer_z_velocity() if letter == "Z" else self._printer_velocity()
        default_accel = self._printer_z_accel() if letter == "Z" else self._printer_accel()
        joint_velocity = self._stepper_velocity(stepper) or default_velocity
        joint_accel = self._stepper_accel(stepper) or default_accel
        # The motor cannot step faster than its step generator: a faster
        # axis limit only turned into following error (the driver clamps
        # the step rate). On CoreXY the INI caps the path speed from it too.
        motor_cap = self._step_rate_velocity_cap(stepper.step_pin, abs(stepgen_scale(stepper)))
        if motor_cap is not None:
            joint_velocity = min(joint_velocity, motor_cap)
        # Towards the switch: homing_positive_dir when the .cfg says,
        # else from which end of travel position_endstop is at; a
        # gantry motor follows its primary joint.
        explicit = getattr(stepper, "homing_positive_dir", None)
        if explicit is not None:
            positive: bool | None = bool(explicit)
        elif fallback is not None and fallback.home_search_vel:
            positive = fallback.home_search_vel > 0
        else:
            positive = None
        retract_raw = getattr(stepper, "homing_retract_dist", None)
        if retract_raw is None and fallback is not None:
            retract = abs(fallback.home_offset - fallback.home_position)
        else:
            retract = float(retract_raw) if retract_raw is not None else _HOME_BACKOFF_MM
        return Joint(
            joint_number=joint_number,
            axis_letter=letter,
            min_limit=min_limit,
            max_limit=max_limit,
            max_velocity=joint_velocity,
            max_acceleration=joint_accel,
            stepgen_maxaccel=joint_accel * 1.1,
            motor_max_velocity=motor_cap,
            home_position=self._home_position_with_backoff(
                position_endstop, min_limit, max_limit, retract, positive),
            home_offset=position_endstop,
            home_search_vel=self._toward_switch(homing_speed or 10.0, position_endstop, min_limit, max_limit, positive),
            home_latch_vel=self._toward_switch(latch_speed or homing_speed or 10.0, position_endstop, min_limit,
                                               max_limit, positive),
            home_sequence=_HOME_SEQUENCE_BY_AXIS.get(letter, _FIRST_HOME_SEQUENCE),
            scale=stepgen_scale(stepper) * self._direction_sign(stepper),
            ferror=2.0 if letter != "Y" else 9.0,
            min_ferror=1.0 if letter != "Y" else 5.0,
            step_pin=stepper.step_pin,
            dir_pin=stepper.dir_pin,
            enable_pin=stepper.enable_pin,
        )

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    @staticmethod
    def _toward_switch(
        speed: float, position_endstop: float, min_limit: float, max_limit: float, positive: bool | None = None,
    ) -> float:
        """Signed ``HOME_SEARCH_VEL``/``HOME_LATCH_VEL``: LinuxCNC homes in
        the direction of the velocity's sign, so a switch at the *min* end
        of travel needs a negative velocity, one at the max end a positive
        one. Same min/max split as :meth:`_home_position_with_backoff`. A
        joint without a real travel range (extruder) keeps it positive.
        Latch uses the same sign as search: back off, then re-approach the
        switch slowly. ``positive`` (``homing_positive_dir``) overrides the
        min/max split.
        """
        if max_limit <= min_limit:
            return speed
        if positive is not None:
            return speed if positive else -speed
        midpoint = (min_limit + max_limit) / 2
        return speed if position_endstop >= midpoint else -speed

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    @staticmethod
    def _direction_sign(stepper: Stepper) -> float:
        """``-1`` when ``dir_pin`` is inverted (``!PF12`` / ``!par0:09``).

        The inversion is expressed as a negative ``SCALE`` in
        ``machine.ini`` instead of hardware-specific pin inversion — it
        works identically on every board (Remora's firmware cannot invert
        a pin at all, parport's ``-out-invert`` is no longer used for DIR).
        """
        raw = getattr(stepper, "dir_pin", None)
        if not raw:
            return 1.0
        try:
            return -1.0 if PinStringMapper.from_string(str(raw)).invert else 1.0
        except ValueError:
            return 1.0

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    @staticmethod
    def _home_position_with_backoff(
        position_endstop: float, min_limit: float, max_limit: float,
        backoff: float = _HOME_BACKOFF_MM, positive: bool | None = None,
    ) -> float:
        """``HOME`` (final resting position) pulls back off ``HOME_OFFSET``
        (the switch's own coordinate) by :data:`_HOME_BACKOFF_MM`.

        Verified against a real, working PrintNC machine.ini (Z:
        ``HOME_OFFSET = 135`` / ``HOME = 130``, a 5mm gap). Without
        it, a joint parks exactly ON its switch — harmless alone, but
        a real crash when two axes SHARE one physical switch and home
        in different sequence phases (this machine's X/Z on pin 13):
        the first axis stays resting on the shared switch, so when
        the second axis starts homing it sees a switch already
        active, drives away expecting it to release, and never stops
        because the first axis is still physically pressing it.

        Direction follows which end of travel the switch sits at — a
        joint homing at ``max_limit`` backs off toward smaller values,
        one homing at ``min_limit`` backs off toward larger ones. A
        joint with no real travel range at all (``min_limit ==
        max_limit`` — the synthesised extruder joint, which has
        neither a switch nor a meaningful `HOME`) is left alone.

        ``backoff`` is ``homing_retract_dist`` (default 5 mm), ``positive``
        ``homing_positive_dir`` (default: the min/max split).
        """
        if max_limit <= min_limit:
            return position_endstop
        if positive is None:
            positive = position_endstop >= (min_limit + max_limit) / 2
        return position_endstop - backoff if positive else position_endstop + backoff

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    def _apply_axis_envelope_from_joint(self, axis: Axis, joint: Joint) -> None:
        axis.max_velocity = joint.max_velocity
        axis.max_acceleration = joint.max_acceleration
        axis.min_limit = joint.min_limit
        axis.max_limit = joint.max_limit

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    def _make_extruder_joint(self, extruder, joint_number: int) -> Joint:
        """Build a synthetic :class:`Joint` for an :class:`Extruder`.

        The Extruder dataclass carries the stepper fields
        (``step_pin`` / ``dir_pin`` / ``enable_pin`` /
        ``microsteps`` / ``rotation_distance``); we re-use
        :meth:`_make_joint` so the velocity / acceleration defaults
        match the Cartesian joints.
        """
        # The extruder has no ``axis`` attribute on the dataclass;
        # create a stub :class:`Stepper` so the existing helper can
        # compute scale + velocity without a full rewrite.
        from models.machineconfig import Stepper

        stub = Stepper(
            axis="A",
            step_pin=extruder.step_pin,
            dir_pin=extruder.dir_pin,
            enable_pin=extruder.enable_pin,
            microsteps=extruder.microsteps,
            rotation_distance=extruder.rotation_distance,
            full_steps_per_rotation=getattr(extruder, "full_steps_per_rotation", None),
            gear_ratio=getattr(extruder, "gear_ratio", None),
        )
        joint = self._make_joint(stub, "A", joint_number=joint_number)
        # Its own limits, not X / Y's: Klipper's extrude-only velocity /
        # accel, and never faster than its step generator can step.
        velocity, accel = self._extrude_only_limits(extruder)
        cap = self._step_rate_velocity_cap(extruder.step_pin, abs(joint.scale))
        if cap is not None:
            velocity = min(velocity, cap)
        joint.max_velocity = velocity
        joint.max_acceleration = accel
        joint.stepgen_maxaccel = accel * 1.1
        joint.ferror = EXTRUDER_FERROR
        joint.min_ferror = EXTRUDER_MIN_FERROR
        # Filament is continuous and there is no endstop (exturder.md § 3):
        # unbounded travel, and "homed" in place at once (search velocity
        # 0) in the first phase — a soft limit of 0..0, or a switch search
        # on a joint without a switch, would make it unusable once homed.
        joint.min_limit = EXTRUDER_MIN_LIMIT
        joint.max_limit = EXTRUDER_MAX_LIMIT
        joint.home_position = 0.0
        joint.home_offset = 0.0
        joint.home_search_vel = 0.0
        joint.home_latch_vel = 0.0
        joint.home_sequence = 0
        return joint

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    def _extrude_only_limits(self, extruder) -> tuple[float, float]:
        """Klipper's ``max_extrude_only_velocity`` / ``_accel`` (mm/s,
        mm/s^2), else its defaults: the printer's ``max_velocity`` /
        ``max_accel`` times ``max_extrude_cross_section`` (default 4 x
        nozzle_diameter^2) / the filament's area; without nozzle /
        filament diameter, the printer's own."""
        velocity = extruder.max_extrude_only_velocity
        accel = extruder.max_extrude_only_accel
        if velocity is None or accel is None:
            ratio = None
            filament = extruder.filament_diameter
            cross_section = extruder.max_extrude_cross_section
            if cross_section is None and extruder.nozzle_diameter:
                cross_section = 4.0 * extruder.nozzle_diameter ** 2
            if cross_section and filament:
                ratio = cross_section / (math.pi * (filament / 2.0) ** 2)
            if velocity is None:
                velocity = self._printer_velocity() * ratio if ratio else self._printer_velocity()
            if accel is None:
                accel = self._printer_accel() * ratio if ratio else self._printer_accel()
        return float(velocity), float(accel)

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    def _step_rate_velocity_cap(self, step_pin: str | None, steps_per_mm: float) -> float | None:
        """The fastest the extruder's Remora step generator can go (mm/s),
        with STEP_RATE_MARGIN: a CAN node's 20 kHz, a remora-spi board's
        ``step_rate`` or base thread. ``None`` for any other MCU (its own
        limits apply)."""
        if not steps_per_mm:
            return None
        from MachineConfigParser import split_pin

        mcu_name, _ = split_pin(step_pin)
        mcu = self.graph.mcus.get(mcu_name or "mcu")
        connection = getattr(mcu, "connection", None)
        if connection == "remora-can":
            rate = NODE_MAX_STEP_RATE
        elif connection == "remora-spi":
            rate = float(
                getattr(mcu, "step_rate", None) or getattr(mcu, "pru_base_freq", None) or REMORA_DEFAULT_BASE_FREQ
            )
        else:
            return None
        return STEP_RATE_MARGIN * rate / steps_per_mm

    # ----- Velocity helpers ---------------------------------------- #

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    def _printer_velocity(self) -> float:
        if self.graph.printer and self.graph.printer.max_velocity is not None:
            return float(self.graph.printer.max_velocity)
        return 250.0

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    def _printer_accel(self) -> float:
        if self.graph.printer and self.graph.printer.max_accel is not None:
            return float(self.graph.printer.max_accel)
        return 750.0

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    def _printer_z_velocity(self) -> float:
        """``[machine] max_z_velocity``, falling back to a Z-specific
        default — never to :meth:`_printer_velocity` (X/Y's), since a
        real CNC's Z axis (fighting gravity, usually a leadscrew) is
        almost always far slower than the gantry."""
        if self.graph.printer and self.graph.printer.max_z_velocity is not None:
            return float(self.graph.printer.max_z_velocity)
        return 5.0

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    def _printer_z_accel(self) -> float:
        """``[machine] max_z_accel``, same Z-specific-default rule as
        :meth:`_printer_z_velocity`."""
        if self.graph.printer and self.graph.printer.max_z_accel is not None:
            return float(self.graph.printer.max_z_accel)
        return 200.0

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    def _stepper_velocity(self, stepper: Stepper) -> float:
        raw = getattr(stepper, "max_velocity", None)
        return float(raw) if raw is not None else 0.0

    # @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
    def _stepper_accel(self, stepper: Stepper) -> float:
        raw = getattr(stepper, "max_accel", None)
        return float(raw) if raw is not None else 0.0


__all__ = [
    "AxisBuilder",
    "AxisMappingPolicy",
    "FULL_STEPS_PER_REVOLUTION",
    "stepgen_scale",
]