"""Homing routine — runs a machine's ``[homing_override]``
(`.agent/component/homing_override.md`).

LinuxCNC cannot home from G-code: homing needs MANUAL mode and a
program runs in AUTO. So the routine (``hardware.json``'s
``homing_override.gcode``) runs here, one line at a time, on a worker
thread like a macro (:class:`MacroExecutionService`):

* ``G28 X`` — MANUAL mode, ``home(<joint of X>)``, wait until every
  joint of X is homed (a gantry's twin joints home together through
  their shared negative ``HOME_SEQUENCE``);
* ``G28`` — ``home(-1)``: every joint by ``HOME_SEQUENCE``;
* anything else — MDI, waiting until the interpreter is idle again.

The routine stops at the first failure (E-stop, machine off, a line
LinuxCNC rejects, a joint that stops homing without being homed, a
timeout) and says why in the console log. The generator sets
``[TRAJ] NO_FORCE_HOMING = 1`` for such a machine so the routine's
moves run before every joint is homed; :meth:`require_homed` keeps a
program from starting on a machine that is not.

With the empty-bed check on (``services.vision.BedCheckService``) a homing
that includes Z homes X and Y first, then looks at the bed, then homes Z.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional

from core.homing_routine import HomingStep, homed_axes, parse_homing_routine
from models.machineconfig.HardwareJsonModels import SafeZHome, ZVirtualEndstop
from exceptions import BadRequestError, ConflictError
from hardware import dispatch_mdi, get_stat_channel, linuxcnc
from hardware.Connection import MachineState, execute_sync_cmd, stoppable_sequence
from services.machine.ConsoleLogger import LogLevel, get_console_logger
from services.machine.HardwareConfigService import HardwareConfigService
from services.program.MacroExecutionService import MacroExecutionService, get_macro_execution_service

if TYPE_CHECKING:
    from services.vision.BedCheckService import BedCheckService

logger = logging.getLogger("backend.services.motion.HomingRoutineService")

_MODE_MANUAL = getattr(linuxcnc, "MODE_MANUAL", 1)
_POLL_S = 0.05
#: Longest a single home step may take (slow search + latch on a long axis).
HOME_TIMEOUT_S = 180.0
#: A joint that is neither homed nor homing this long after ``home()``
#: never started — LinuxCNC refused it (the reason is on its error channel).
HOME_START_GRACE_S = 2.0


class HomingRoutineService:
    """Runs the machine's homing routine; one at a time."""

    def __init__(
        self,
        config: Optional[HardwareConfigService] = None,
        macros: Optional[MacroExecutionService] = None,
        joints_of: Optional[Callable[[str], List[int]]] = None,
        bed_check: Optional[BedCheckService] = None,
    ) -> None:
        self._config = config or HardwareConfigService()
        self._macros = macros
        self._joints_of = joints_of
        self._bed_check = bed_check
        self._worker: Optional[threading.Thread] = None
        self._lock = threading.Lock()

    # -- configuration ---------------------------------------------------- #

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def override(self) -> Optional[Dict[str, Any]]:
        """``hardware.json``'s ``homing_override``, or ``None``."""
        value = self._config.load_payload().get("homing_override")
        return value if isinstance(value, dict) and value.get("gcode") else None

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def handles(self, axis: str) -> bool:
        """Does homing ``axis`` go through this service — the routine, a Z
        that homes on the probe, or the bed check before Z (``"all"``
        includes Z)?"""
        return self.applies_to(axis) or (
            axis.lower() in ("all", "z") and (self.virtual_z() is not None or self._bed_guard() is not None)
        )

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def applies_to(self, axis: str) -> bool:
        """Does homing ``axis`` (a letter, or ``"all"``) run the routine?"""
        override = self.override()
        if override is None:
            return False
        return axis == "all" or axis.lower() in str(override.get("axes") or "")

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def _axis_joints(self, letter: str) -> List[int]:
        if self._joints_of is not None:
            return self._joints_of(letter)
        for axis in self._config.get_axes():
            if str(axis.get("id", "")).lower() == letter.lower():
                return [int(j) for j in axis.get("joint_numbers") or []]
        return []

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def _all_joints(self) -> List[int]:
        return sorted({j for axis in self._config.get_axes() for j in axis.get("joint_numbers") or []})

    # -- running ---------------------------------------------------------- #

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def is_running(self) -> bool:
        worker = self._worker
        return worker is not None and worker.is_alive()

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def join(self, timeout: Optional[float] = None) -> None:
        worker = self._worker
        if worker is not None:
            worker.join(timeout)

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def routine(self) -> tuple[List[HomingStep], List[str]]:
        """What "home the machine" runs: the ``[homing_override]`` routine
        and its switch-less axes, or a plain ``G28`` (every joint by
        ``HOME_SEQUENCE``) on a machine without one."""
        override = self.override()
        if override is None:
            return [HomingStep(kind="home", line="G28")], []
        steps = parse_homing_routine(str(override["gcode"]))
        return steps, [str(a) for a in override.get("home_in_place") or []]

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def run_blocking(self, stat: Any) -> Optional[str]:
        """Home the machine on the calling (worker) thread — a print's
        ``G28`` before it starts; the reason it stopped, or ``None``."""
        steps, in_place = self.routine()
        return self._run(steps, in_place)

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def start(self, steps: Optional[List[HomingStep]] = None, then: Optional[Callable[[], None]] = None) -> None:
        """Check the machine and start the routine (or ``steps``, e.g. an
        MDI ``G28 X``) on a worker thread; returns at once. Progress and
        failures go to the console log. ``then`` runs on the worker after
        the last step, only when every step succeeded."""
        override = self.override()
        if steps is None:
            if override is None:
                raise BadRequestError("This machine has no [homing_override] routine.")
            steps = parse_homing_routine(str(override["gcode"]))
            in_place = [str(a) for a in override.get("home_in_place") or []]
        else:
            in_place = []

        stat = get_stat_channel()
        if stat is None:
            raise BadRequestError("Cannot home: LinuxCNC is not running.")
        stat.poll()
        if stat.estop:
            raise BadRequestError("Cannot home while the machine is in E-STOP.")
        if stat.task_state != MachineState.ON.value:
            raise BadRequestError("Turn the machine on before homing.")
        macros = self._macros or get_macro_execution_service()
        if macros.is_running():
            raise ConflictError("A macro is still running.")

        with self._lock:
            if self.is_running():
                raise ConflictError("The homing routine is already running.")
            self._worker = threading.Thread(
                target=self._run_worker, args=(steps, in_place, then), name="homing-routine", daemon=True
            )
            self._worker.start()

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    @stoppable_sequence()
    def _run_worker(self, steps: List[HomingStep], in_place: Optional[List[str]] = None,
                    then: Optional[Callable[[], None]] = None) -> None:
        console = get_console_logger()
        try:
            reason = self._run(steps, in_place or [])
        except Exception as exc:  # noqa: BLE001 - report, don't die silently
            logger.exception("Homing routine crashed: %s", exc)
            reason = str(exc)
        if reason is None:
            console.log_event("Homing routine finished.", level=LogLevel.INFO, source="CMD")
            if then is not None:
                try:
                    then()
                except Exception as exc:  # noqa: BLE001 - no caller left to tell
                    logger.exception("The command after the homing failed: %s", exc)
                    console.log_event(f"The command after the homing failed: {exc}", level=LogLevel.ERROR, source="CMD")
        else:
            console.log_event(f"Homing routine aborted: {reason}", level=LogLevel.ERROR, source="CMD")

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def _run(self, steps: List[HomingStep], in_place: Optional[List[str]] = None) -> Optional[str]:
        """Every step in order, then the switch-less axes (``home_in_place``,
        an extruder) — always, also when already homed: homing one in
        place sets it to 0 without a move, so a print's absolute A starts
        from 0 (it used to keep the last print's thousands of mm, and the
        next print wound the filament all the way back). The reason it
        stopped, or ``None``."""
        stat = get_stat_channel()  # per-thread channel (channel_stat.py)
        if stat is None:
            return "LinuxCNC is not running."
        console = get_console_logger()
        console.log_event(f"Running the homing routine ({len(steps)} step(s)).", level=LogLevel.INFO, source="CMD")
        self._unhome_outside_limits(stat)
        guard = self._bed_guard()
        homed = homed_axes(steps)
        if homed is not None and "Z" not in homed:
            guard = None
        done: set[str] = set()  # homed in this run
        for step in steps:
            if step.kind == "home" and guard is not None:
                reason, passed = self._home_guarded(stat, step, guard, done)
                if passed:
                    guard = None  # once per run
            elif step.kind == "home":
                reason = self._home(stat, step)
            elif step.kind == "z_tilt":
                reason = self._z_tilt(stat)
            elif step.kind == "bed_mesh":
                reason = self._bed_mesh(stat, step.line)
            elif step.kind == "level":
                from services.motion.LevelingService import level

                reason = level(stat)
            else:
                reason = self._mdi(stat, step.line)
            if reason is not None:
                return f"{step.line!r}: {reason}"
        for letter in in_place or []:
            if self._axis_joints(letter):
                reason = self._home(stat, HomingStep(kind="home", line=f"G28 {letter.upper()}", axes=(letter.upper(),)))
                if reason is not None:
                    return f"homing axis {letter.upper()} in place: {reason}"
        execute_sync_cmd("mode", 1.0, _MODE_MANUAL)
        return None

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    def _bed_guard(self) -> Optional[BedCheckService]:
        """The empty-bed check, when it is switched on."""
        if self._bed_check is None:
            from services.vision.BedCheckService import get_bed_check_service

            self._bed_check = get_bed_check_service()
        return self._bed_check if self._bed_check.enabled() else None

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    def _home_guarded(self, stat: Any, step: HomingStep, guard: BedCheckService,
                      done: set[str]) -> tuple[Optional[str], bool]:
        """``step`` with the bed check in it: as soon as X and Y are homed
        in this run — before the routine moves the head over the bed, and
        before Z. A step that homes Z earlier homes X and Y first. The
        reason it stopped, and whether the check passed."""
        letters = [a.upper() for a in step.axes] or [
            str(a.get("id", "")).upper() for a in self._config.get_axes()
        ]
        with_z = "Z" in letters
        first = [l for l in letters if l != "Z"]
        if with_z:
            first = [l for l in ("Y", "X") if l not in first and l not in done and self._axis_joints(l)] + first
        reason = self._home_axes(stat, first)
        if reason is not None:
            return reason, False
        done.update(first)
        if not with_z and any(l not in done and self._axis_joints(l) for l in ("X", "Y")):
            return None, False
        reason = guard.refuse_z_homing()
        if reason is not None:
            return reason, False
        if with_z:
            reason = self._home(stat, HomingStep(kind="home", line=step.line, axes=("Z",)))
        return reason, True

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    def start_xy(self, then: Optional[Callable[[], None]] = None) -> None:
        """The homing as far as X and Y, then stop: the head where the bed
        check looks past it. Z is not homed. ``then``: see :meth:`start`."""
        steps: List[HomingStep] = []
        missing = {l for l in ("X", "Y") if self._axis_joints(l)}
        for step in self.routine()[0]:
            if step.kind == "home":
                axes = tuple(l for l in ([a.upper() for a in step.axes] or sorted(missing)) if l != "Z")
                if not axes:
                    break  # Z first: X and Y without the routine's Z part
                steps.append(HomingStep(kind="home", line=step.line, axes=axes))
                missing -= set(axes)
                if not missing:
                    break
            elif step.kind == "mdi":
                steps.append(step)
        if missing:
            steps.append(HomingStep(kind="home", line="G28 X Y", axes=tuple(sorted(missing))))
        self.start(steps, then)

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def xy_homed(self) -> bool:
        """Are X and Y homed (those the machine has)? False without LinuxCNC."""
        stat = get_stat_channel()
        if stat is None:
            return False
        stat.poll()
        return all(self._axis_homed(stat, a) for a in ("X", "Y") if self._axis_joints(a))

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    @staticmethod
    def _unhome_outside_limits(stat: Any) -> List[int]:
        """Unhome every homed joint whose position is outside its soft limits.

        LinuxCNC refuses every coordinated move while a homed joint is out
        of its limits ("Linear move ... would exceed X's negative limit",
        "Joint must be unhomed, jogged into limits, rehomed") — the
        routine's own first move (``G0 Z5``) included. A following-error
        stop on a fast move can leave X / Y a little below 0. The routine
        homes them again anyway; unhomed, LinuxCNC checks no limits for
        them (``NO_FORCE_HOMING``). The joints unhomed."""
        stat.poll()
        joints = list(getattr(stat, "joint", None) or ())
        homed = list(getattr(stat, "homed", ()) or ())
        outside: List[int] = []
        for j, info in enumerate(joints):
            if not (j < len(homed) and homed[j]) or not isinstance(info, dict):
                continue
            pos, low, high = info.get("output"), info.get("min_position_limit"), info.get("max_position_limit")
            if pos is None or low is None or high is None:
                continue
            if pos < low - 1e-9 or pos > high + 1e-9:
                outside.append(j)
        if not outside:
            return []
        execute_sync_cmd("mode", 1.0, _MODE_MANUAL)
        execute_sync_cmd("teleop_enable", 1.0, 0)
        console = get_console_logger()
        for j in outside:
            info = joints[j]
            execute_sync_cmd("unhome", 1.0, j)
            console.log_event(
                f"Joint {j} was outside its limits ({info['output']:.3f} not in "
                f"{info['min_position_limit']:g} .. {info['max_position_limit']:g}): unhomed, "
                "the routine homes it again.",
                level=LogLevel.WARNING, source="CMD",
            )
        return outside

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    @staticmethod
    def _z_tilt(stat: Any) -> Optional[str]:
        from services.motion.ZTiltService import ZTiltError, get_z_tilt_service

        try:
            get_z_tilt_service().run(stat)
        except (ZTiltError, BadRequestError) as exc:
            return str(getattr(exc, "detail", None) or exc)
        return None

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    @staticmethod
    def _bed_mesh(stat: Any, line: str) -> Optional[str]:
        from services.motion.BedMeshProbeService import BedMeshError, get_bed_mesh_probe_service

        try:
            get_bed_mesh_probe_service().run_command(line, stat)
        except (BedMeshError, BadRequestError) as exc:
            return str(getattr(exc, "detail", None) or exc)
        return None

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def _mdi(self, stat: Any, line: str) -> Optional[str]:
        try:
            serial = dispatch_mdi(line)
        except Exception as exc:  # noqa: BLE001 - LinuxCNC refused the line
            return f"LinuxCNC refused it ({exc})."
        return MacroExecutionService._wait_until_idle(stat, serial)

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def virtual_z(self) -> Optional[ZVirtualEndstop]:
        """``hardware.json``'s ``z_virtual_endstop`` (Z homes on the
        probe), or ``None``."""
        from models.machineconfig.HardwareRecords import HardwareRecords

        return HardwareRecords.z_virtual_endstop(self._config.load_payload())

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def safe_z_home(self) -> Optional[SafeZHome]:
        """Where X / Y go before Z homes (``hardware.json``'s
        ``safe_z_home``), or ``None``: Z homes where it stands."""
        from models.machineconfig.HardwareRecords import HardwareRecords

        return HardwareRecords.safe_z_home(self._config.load_payload())

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def _axis_homed(self, stat: Any, letter: str) -> bool:
        stat.poll()
        homed = list(getattr(stat, "homed", ()) or ())
        joints = self._axis_joints(letter)
        return bool(joints) and all(j < len(homed) and homed[j] for j in joints)

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def _to_z_home_position(self, stat: Any, safe: SafeZHome) -> Optional[str]:
        """The Z lift (``z_hop``) and X / Y to the Z home position."""
        if safe.z_hop > 0:
            for line in (f"G91 G1 Z{safe.z_hop:g} F{safe.z_hop_speed * 60:.0f}", "G90"):
                reason = self._mdi(stat, line)
                if reason is not None:
                    return f"{line!r}: {reason}"
        line = f"G53 G1 X{safe.x:g} Y{safe.y:g} F{safe.speed * 60:.0f}"
        reason = self._mdi(stat, line)
        return None if reason is None else f"{line!r}: {reason}"

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def _home(self, stat: Any, step: HomingStep) -> Optional[str]:
        safe = self.safe_z_home()
        letters = [a.upper() for a in step.axes]
        if safe is not None and (not letters or "Z" in letters):
            # Z always homes at the same place ([safe_z_home], or the bed
            # centre for a probe-homed Z): the other axes first (X / Y also
            # when only Z was asked for and they are not homed), then X / Y
            # to the Z home position, then Z. Without it the first home
            # touched down where X / Y had homed — the corner.
            others = [l for l in letters if l != "Z"] if letters else [
                str(a.get("id", "")).upper() for a in self._config.get_axes()
                if str(a.get("id", "")).lower() != "z"
            ]
            for needed in ("Y", "X"):
                if needed not in others and self._axis_joints(needed) and not self._axis_homed(stat, needed):
                    others.insert(0, needed)
            for letter in others:
                reason = self._home_axes(stat, [letter])
                if reason is not None:
                    return reason
            reason = self._to_z_home_position(stat, safe)
            if reason is not None:
                return f"moving to the Z home position: {reason}"
            return self._home_axes(stat, ["Z"])
        virtual = self.virtual_z()
        if virtual is not None:
            # Z homes on the probe, last: a bare G28 homes every other axis
            # first. LinuxCNC's own homing with the probe as the Z home
            # switch, kept off motion.probe-input outside probing moves
            # (ProbeHalMapper) — a G38.2 search from an unhomed Z is refused
            # by the soft limits ("Probe move would exceed Z's negative limit").
            letters = [a.upper() for a in step.axes] or [
                str(a.get("id", "")).upper() for a in self._config.get_axes()
                if str(a.get("id", "")).lower() != "z"
            ] + ["Z"]
            for letter in letters:
                reason = self._home_axes(stat, [letter])
                if reason is not None:
                    return reason
            return None
        if not step.axes:
            targets = [(-1, self._all_joints())]
        else:
            targets = []
            for letter in step.axes:
                joints = self._axis_joints(letter)
                if not joints:
                    return f"this machine has no axis {letter}."
                targets.append((joints[0], joints))
        for command_joint, joints in targets:
            execute_sync_cmd("mode", 1.0, _MODE_MANUAL)
            execute_sync_cmd("teleop_enable", 1.0, 0)
            execute_sync_cmd("home", 1.0, command_joint)
            reason = self._wait_homed(stat, joints)
            if reason is not None:
                return reason
        return None

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def _home_axes(self, stat: Any, letters: List[str]) -> Optional[str]:
        for letter in letters:
            joints = self._axis_joints(letter)
            if not joints:
                return f"this machine has no axis {letter}."
            execute_sync_cmd("mode", 1.0, _MODE_MANUAL)
            execute_sync_cmd("teleop_enable", 1.0, 0)
            execute_sync_cmd("home", 1.0, joints[0])
            reason = self._wait_homed(stat, joints)
            if reason is not None:
                return reason
        return None


    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    @staticmethod
    def _wait_homed(stat: Any, joints: List[int], timeout: float = HOME_TIMEOUT_S) -> Optional[str]:
        """Block until every joint in ``joints`` is homed; the reason it
        failed otherwise."""
        start = time.monotonic()
        started = False
        while True:
            stat.poll()
            if stat.estop:
                return "machine entered E-Stop while homing."
            if stat.task_state != MachineState.ON.value:
                return "machine was turned off while homing."
            homed = list(getattr(stat, "homed", ()) or ())
            if all(j < len(homed) and homed[j] for j in joints):
                return None
            joint_info = getattr(stat, "joint", None)
            if joint_info is not None:
                homing = any(
                    j < len(joint_info) and joint_info[j].get("homing") for j in joints
                )
                elapsed = time.monotonic() - start
                if homing:
                    started = True
                elif started or elapsed > HOME_START_GRACE_S:
                    return (
                        f"joint(s) {', '.join(map(str, joints))} stopped homing without being "
                        "homed (home switch not reached? see LinuxCNC's error message)."
                    )
            if time.monotonic() - start > timeout:
                return f"joint(s) {', '.join(map(str, joints))} not homed after {timeout:.0f} s."
            time.sleep(_POLL_S)

    # -- program guard ---------------------------------------------------- #

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def require_homed(self) -> None:
        """Refuse to run a program on a machine with a homing routine
        until every joint is homed — ``NO_FORCE_HOMING = 1`` means
        LinuxCNC no longer refuses it itself."""
        if self.override() is None and self.virtual_z() is None:
            return
        stat = get_stat_channel()
        if stat is None:
            return
        stat.poll()
        homed = list(getattr(stat, "homed", ()) or ())
        missing = [j for j in self._all_joints() if not (j < len(homed) and homed[j])]
        if missing:
            raise ConflictError(
                f"Home the machine first (joint(s) {', '.join(map(str, missing))} not homed)."
            )


_SERVICE: Optional[HomingRoutineService] = None


# @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
def get_homing_routine_service() -> HomingRoutineService:
    global _SERVICE
    if _SERVICE is None:
        _SERVICE = HomingRoutineService()
    return _SERVICE


__all__ = ["HomingRoutineService", "get_homing_routine_service"]
