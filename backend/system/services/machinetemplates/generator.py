"""Template generation orchestrator.

Generates the per-machine template set from a profile ``.cfg``:

    profiles/<path>.cfg  ->  machines/<target_folder>/<stem>/configs/
                               machine.cfg              (verbatim source copy)
                               hardware.json             (real, existing generator)
                               machine.ini               (live INI — see ini_template_generator)
                               machine.hal               (real compiled wiring — see
                                                           _compile_machine)
                               config_<mcu_id>.txt       (Remora firmware payload, one per
                                                           Remora MCU)
                               vfd_<mcu_id>.ini          (VFD serial settings, one per
                                                           vfd_rs485 MCU)
                               custom.hal                (loads webgui, sources the file below)
                               webgui_connections.hal    (seeded with real spindle/heater bindings —
                                                           see _render_webgui_connections_starter)
                               postgui_call_list.hal     (empty placeholder; referenced by machine.ini)
                               user.hal                  (the operator's own HAL — kept across
                                                           regenerations, see USER_HAL_TEMPLATE)
                               calibration.ini           (measured calibration values — kept across
                                                           regenerations)
                               tool.tbl                  (tools 1-99 pre-registered, Z/D zeroed —
                                                           see TOOL_TABLE_TEMPLATE)

The MCU sidecars (``config_<mcu_id>.txt``, ``vfd_<mcu_id>.ini``) are
keyed by MCU id, not a fixed name — a machine with two Remora boards
gets ``config_mcu_a.txt`` and ``config_mcu_b.txt``, never one file two
boards silently collide on. They are not in :data:`GENERATED_FILES` —
that list is the fixed files every generation writes; these are as
dynamic as the machine's own MCU list.

A profile that does not compile (validator errors, an unrouted MCU)
raises :class:`MachineInvalidError` before any file is written — the
router answers 422 with every diagnostic, never a 200 with a broken
``machine.hal``.

The machine name is the source file stem. When the target machine
folder already exists :class:`MachineExistsError` is raised unless
``confirm_override`` is set — the router translates that into a 409
the frontend confirms before retrying, and every file including
``webgui_connections.hal`` is regenerated from scratch (an operator
who clicked through "this will replace the existing configuration"
gets exactly that — no file is quietly spared, hand-wiring included —
except ``user.hal``, the operator's own HAL, which is kept as it was).
The one machine a regenerate can never touch, confirmed or not, is
whichever one is currently selected as "main" (see
:class:`MainMachineProtectedError`) — that one has to be deleted by
hand first.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from MachineConfigParser import parse_config
from core.calibration_file import calibration_path
from domain_file_services import paths
from domain_file_services.ConfigFileService import ConfigFileService
from domain_file_services.MachineFileService import MachineFileService
from models.machineconfig.HardwareRecords import HardwareRecords
from services.halcompiler.components.InputPinHalMapper import InputPinHalMapper
from services.halcompiler.components.JointShapeHalMapper import JointShapeHalMapper
from services.halcompiler.components.MotionSystemHalMapper import BASE_PERIOD_REF
from services.halcompiler import (
    MachineValidator,
    UnsupportedMcuError,
    assemble_machine,
    HalPinValidator,
    render_hal,
    render_webgui_connections,
    validate_machine,
)
from models.machineconfig.DiagnosticModels import Diagnostic, Severity
from services.BedMeshService import get_bed_mesh_service
from services.machineconfig import AxisBuilder, AxisMappingPolicy
from services.machineconfig.hardware_json_generator import build_hardware_json

from .ini_template_generator import SUBROUTINES_DIR, render_ini_template
from .marlin_mcodes import M600_REMAP

logger = logging.getLogger("backend.services.machinetemplates")

#: Basenames every generation writes into ``configs/``.
GENERATED_FILES = (
    "machine.cfg",
    "hardware.json",
    "machine.ini",
    "machine.hal",
    "custom.hal",
    "webgui_connections.hal",
    "postgui_call_list.hal",
    "user.hal",
    "tool.tbl",
)

#: The one HAL file a regenerate never rewrites — the operator's own.
USER_HAL = "user.hal"
USER_HAL_TEMPLATE = """\
# user.hal - your own HAL lines. NOT regenerated: kept as it is when the
# machine is regenerated from its .cfg (every other file is rewritten).
#
# Runs after machine.hal (its signals exist) and before custom.hal /
# webgui_connections.hal. Load extra components here, e.g. for a
# [temperature_sensor] with sensor_type: hal:
#
#   loadusr -Wn mysensor mysensor-program
#
# and then sensor_pin: mysensor.temp in machine.cfg.
"""

#: The venv interpreter + machine backend entrypoint ``custom.hal``
#: loads as the ``webgui`` HAL userspace component. Both paths are
#: absolute (repo-root-relative), matching ``install.sh``'s venv
#: layout, so the generated INI works regardless of where LinuxCNC's
#: working directory ends up at boot.
_VENV_PYTHON = paths.PROJECT_ROOT / "backend" / "venv" / "bin" / "python"
_MACHINE_MAIN = paths.PROJECT_ROOT / "backend" / "machine" / "main.py"

MACHINE_HAL_HEADER = """\
# machine.hal - machine HAL: loads and connects the HAL components
# (MCU driver, motion, spindle, heaters, ...) of "{machine_name}".
#
# AUTO-GENERATED by the LinuxCNC_UI machine templates - do not edit.
# Every change here is overwritten when the machine is regenerated.
"""

CUSTOM_HAL_TEMPLATE = """\
# custom.hal - loads the "webgui" HAL component and sources
# webgui_connections.hal once it is up.
#
# AUTO-GENERATED by the LinuxCNC_UI machine templates - do not edit.
# Every change here is overwritten when the machine is regenerated.

# -W waits until the webgui component is ready before its pins are used
loadusr -W -n webgui {python} {main}

source webgui_connections.hal
"""

#: Written every time a machine is (re)generated — see the module
#: docstring. Machine-specific HAL wiring (spindle VFD, overrides,
#: ...) belongs here, not in ``custom.hal``. No longer preserved
#: across a regenerate: a confirmed override replaces it like every
#: other file, and the one machine that can't be overridden at all
#: (the current "main") is blocked before any file is touched — see
#: :class:`MainMachineProtectedError`.
WEBGUI_CONNECTIONS_HEADER = """\
# webgui_connections.hal - connects the UI ("webgui" component) to HAL.
# Sourced by custom.hal, runs after the webgui component is initialised.
#
# AUTO-GENERATED by the LinuxCNC_UI machine templates - do not edit.
# Every change here is overwritten when the machine is regenerated.
"""


# @intent:INT-0079 Generate writes a machine folder (cfg copy, hardware.json, ini, hal) from a profile
def _render_webgui_connections_starter(payload: Dict[str, Any]) -> str:
    """The seed content written for ``webgui_connections.hal`` on
    every generation.

    ``render_webgui_connections`` (``services.halcompiler``) covers
    spindle + heater bindings today; anything it has no tool to bind
    (no spindle, no heater, or a different tool type entirely) simply
    adds nothing, so the header alone is exactly the static starter
    text.
    """
    bindings = render_webgui_connections(payload)
    if not bindings:
        return WEBGUI_CONNECTIONS_HEADER
    return WEBGUI_CONNECTIONS_HEADER + "\n" + bindings


POSTGUI_CALL_LIST_TEMPLATE = """\
# postgui_call_list.hal - HAL commands that run once the GUI has loaded.
#
# AUTO-GENERATED by the LinuxCNC_UI machine templates - do not edit.
# Every change here is overwritten when the machine is regenerated.
"""

#: Every tool number 1-99 is pre-registered with zeroed Z/D offsets.
#: LinuxCNC's ``io`` process treats a `T<n> M6` naming a tool absent
#: from this file as a hard error ("Requested tool not found") and
#: halts the program — but a hardware tool-length-setter workflow
#: measures the real offset live during the M6 macro (typically a
#: ``G10 L1`` overwriting this row in memory) rather than expecting
#: anyone to hand-type lengths here. Pre-registering the full range
#: means any tool number a program references resolves at parse time
#: regardless of which physical tools are actually loaded that day —
#: the table's only job is to exist and not reject a valid number.
#: Format verified against the real, working reference machine's own
#: table, ``machine_config/example/PrintNC-WEBGUI/tool.tbl``.
TOOL_TABLE_TEMPLATE = (
    "; tool.tbl - generated by the LinuxCNC_UI machine templates\n"
    "; Tools 1-99 pre-registered with Z/D zeroed for a dynamic\n"
    "; hardware tool-length-setter workflow -- offsets are measured\n"
    "; and applied live during the M6 macro (G10 L1), not hand-typed\n"
    "; here. Safe to leave as-is.\n"
    + "".join(
        f"T{n} P{n} Z0.0 D0.0 ; Auto-generated dummy tool\n" for n in range(1, 100)
    )
)


# @intent:INT-0079 Generate writes a machine folder (cfg copy, hardware.json, ini, hal) from a profile
def _compile_machine(
    machine_name: str, payload: Dict[str, Any], user_hal: str = ""
) -> tuple[str, Dict[str, str]]:
    """The compiled wiring, or :class:`MachineInvalidError` — never a
    half-working machine.

    Returns ``(machine_hal_text, sidecar_files)`` — ``sidecar_files``
    maps a bare filename (``config_<mcu_id>.txt``, ``vfd_<mcu_id>.ini``
    — see :class:`.HalFragmentModels.HalFragment.files`) to its
    content, one entry per MCU that needed one. Keyed by MCU id, not a
    fixed name, precisely so a machine with two Remora boards gets
    ``config_mcu_a.txt`` *and* ``config_mcu_b.txt`` instead of the
    second one silently overwriting the first.

    Runs before any file is written: a machine that doesn't validate
    or assemble fails the whole generate (the router answers 422 with
    every diagnostic), and the existing machine folder stays as it was.
    """
    diagnostics = validate_machine(payload)
    if MachineValidator.has_errors(diagnostics):
        raise MachineInvalidError(machine_name, [d for d in diagnostics if d.is_error])

    try:
        fragment = assemble_machine(payload)
    except (UnsupportedMcuError, ValueError) as exc:
        raise MachineInvalidError(
            machine_name, [Diagnostic("E_COMPILE", Severity.ERROR, str(exc))]
        ) from exc

    body = render_hal(fragment)
    # A ``type: hal`` sensor pin that nothing creates, or that is already
    # wired, would abort LinuxCNC at start — refuse it here instead.
    pin_errors = HalPinValidator.diagnostics(payload, body, user_hal)
    if pin_errors:
        raise MachineInvalidError(machine_name, pin_errors)
    hal_text = MACHINE_HAL_HEADER.format(machine_name=machine_name) + "\n" + body
    return hal_text, dict(fragment.files)


class MachineInvalidError(Exception):
    """Raised when a profile does not compile into a runnable machine.

    Attributes:
        machine: The machine name (= source file stem).
        diagnostics: Every error found — the operator fixes them in
            one pass.
    """

    def __init__(self, machine: str, diagnostics: List[Diagnostic]) -> None:
        self.machine = machine
        self.diagnostics = diagnostics
        super().__init__(
            f"Machine '{machine}' does not compile ({len(diagnostics)} error(s))."
        )


class MachineExistsError(Exception):
    """Raised when the target machine folder already exists.

    Attributes:
        machine: The machine name (= source file stem).
        existing_files: Relative paths currently on disk under the
            machine folder.
    """

    def __init__(self, machine: str, existing_files: List[str]) -> None:
        self.machine = machine
        self.existing_files = existing_files
        super().__init__(
            f"Machine '{machine}' already exists "
            f"({len(existing_files)} file(s)); pass confirm_override to replace it."
        )


class MainMachineProtectedError(Exception):
    """Raised when generate targets the main machine while LinuxCNC runs it.

    ``confirm_override`` replaces an existing machine's folder (the old
    ``configs/`` is kept as ``configs.previous/``). The router passes the
    main machine as protected only while a LinuxCNC session runs:
    replacing the files a running session uses is the accident this
    blocks. Stopped, the main machine regenerates like any other.

    Attributes:
        machine: The protected machine's name.
    """

    def __init__(self, machine: str) -> None:
        self.machine = machine
        super().__init__(
            f"'{machine}' is the main machine and LinuxCNC is running it. "
            "Stop LinuxCNC, then regenerate."
        )


@dataclass(frozen=True)
class GenerateResult:
    """Outcome of one :func:`generate_machine_templates` run."""

    machine: str
    target_folder: str
    files: List[str] = field(default_factory=list)


# @intent:INT-0079 Generate writes a machine folder (cfg copy, hardware.json, ini, hal) from a profile
def _posix(path: Path) -> str:
    return str(path).replace("\\", "/")


# @intent:INT-0079 Generate writes a machine folder (cfg copy, hardware.json, ini, hal) from a profile
def _normalize_target(target_folder: str) -> str:
    """Normalize the optional target folder to a clean relative prefix."""
    parts = [p for p in (target_folder or "").replace("\\", "/").split("/") if p]
    if any(p in {".", ".."} for p in parts):
        raise ValueError(f"Invalid target folder: {target_folder!r}")
    return "/".join(parts)


# @intent:INT-0079 Generate writes a machine folder (cfg copy, hardware.json, ini, hal) from a profile
def _machine_configs_relpath(machine_name: str, target_folder: str) -> str:
    prefix = f"{target_folder}/" if target_folder else ""
    return f"{prefix}{machine_name}/configs"


# @intent:INT-0079 Generate writes a machine folder (cfg copy, hardware.json, ini, hal) from a profile
def resolve_machine_configs_dir(
    machine_service: MachineFileService, machine_path: str
) -> Path:
    """Resolve an operator-supplied ``machine_path`` to its ``configs/`` dir.

    Accepts either the machine's own folder (``"PrintNC"``) or the
    configs folder directly (``"PrintNC/configs"``) so callers don't
    need to know the internal ``configs/`` nesting convention. Used
    by the ``/deploy`` endpoint and :class:`MachineLifecycleService`
    to find what to copy into ``machine_config/active/``.

    Raises:
        ValueError: ``machine_path`` escapes ``machines/``.
    """
    target = machine_service.safe_join(machine_path)
    if target.is_dir() and target.name == "configs":
        return target
    return target / "configs"


# @intent:INT-0079 Generate writes a machine folder (cfg copy, hardware.json, ini, hal) from a profile
def generate_machine_templates(
    profile_path: str,
    target_folder: str = "",
    confirm_override: bool = False,
    *,
    config_service: Optional[ConfigFileService] = None,
    machine_service: Optional[MachineFileService] = None,
    protected_machine: Optional[str] = None,
) -> GenerateResult:
    """Generate the template set for ``profile_path``.

    Args:
        profile_path: Path relative to ``profiles/``.
        target_folder: Optional folder under ``machines/`` to nest the
            machine folder in (supports operator grouping).
        confirm_override: Replace an existing machine folder without
            the existence check. Once set, *everything* under the
            machine folder is replaced — including
            ``webgui_connections.hal``, which used to survive a
            regenerate; see the module docstring.
        config_service: Override for tests (defaults to the factory).
        machine_service: Override for tests (defaults to the factory).
        protected_machine: The ``target_folder/machine_name`` of the
            currently-selected "main" machine (the router passes
            :meth:`MachineLifecycleService.default_machine`), or
            ``None`` when nothing is protected. When this generate call's
            own target matches it and the folder already exists, the
            call is refused regardless of ``confirm_override`` — see
            :class:`MainMachineProtectedError`.

    Raises:
        FileNotFoundError: The profile does not exist.
        ValueError: Path traversal or invalid target folder.
        MainMachineProtectedError: Target is the protected main machine.
        MachineExistsError: Target exists and ``confirm_override`` is false.
        MachineInvalidError: The profile does not compile; nothing is
            written.
    """
    config_service = config_service or ConfigFileService()
    machine_service = machine_service or MachineFileService()

    source = config_service.safe_join(profile_path)
    if not source.exists() or not source.is_file():
        raise FileNotFoundError(f"Profile not found: {profile_path}")

    machine_name = source.stem
    target_folder = _normalize_target(target_folder)
    configs_rel = _machine_configs_relpath(machine_name, target_folder)
    configs_dir = machine_service.safe_join(configs_rel)
    relative_name = f"{target_folder}/{machine_name}" if target_folder else machine_name

    if configs_dir.exists():
        # Checked before confirm_override, and blocks regardless of
        # it — accepting the generic "replace?" warning must not be
        # able to wipe the one machine actually in service.
        if protected_machine and relative_name == protected_machine:
            raise MainMachineProtectedError(relative_name)
        if not confirm_override:
            existing = sorted(
                str(p.relative_to(machine_service.root)).replace("\\", "/")
                for p in configs_dir.rglob("*")
                if p.is_file()
            )
            raise MachineExistsError(machine_name, existing)

    # Parse once, feed both the wire hardware.json AND the richer
    # in-memory Axis/Joint objects (which carry velocity/accel/scale/
    # home fields hardware.json doesn't serialise) to the INI
    # renderer. SPLIT_INTO_MULTIPLE_JOINTS (rather than the default
    # merge policy) is what makes a multi-motor axis — a dual-Y
    # gantry declared as ``[stepper_y]`` + ``[stepper_y1]`` — render
    # one [JOINT_N] per physical motor instead of collapsing them.
    graph = parse_config(source)
    payload: Dict[str, Any] = build_hardware_json(graph, machine_name)
    axes = AxisBuilder(graph, policy=AxisMappingPolicy.SPLIT_INTO_MULTIPLE_JOINTS).build()

    # user.hal survives the regenerate (read before the folder is
    # cleared) and its components count when the sensor pins are checked.
    user_hal_file = configs_dir / USER_HAL
    user_hal = user_hal_file.read_text(encoding="utf-8") if user_hal_file.is_file() else USER_HAL_TEMPLATE
    # calibration.ini holds the measured values (probe offset, flow, shaper,
    # skew, ...): a regenerate must not throw the calibration away (#130).
    calibration_file = calibration_path(configs_dir)
    calibration = calibration_file.read_bytes() if calibration_file.is_file() else None

    # Compiled before anything is touched: an invalid profile must not
    # replace a working machine with a broken one.
    hal_text, mcu_sidecar_files = _compile_machine(machine_name, payload, user_hal)

    backup = _backup(configs_dir)
    try:
        machine_service.clear_directory(configs_dir)
        (configs_dir / USER_HAL).write_text(user_hal, encoding="utf-8")
        if calibration is not None:
            calibration_file.write_bytes(calibration)
        result = _write_machine(
            configs_dir, configs_rel, machine_name, target_folder, source, payload, axes, hal_text,
            mcu_sidecar_files,
        )
    except Exception:
        if backup is not None:
            _restore(backup, configs_dir)
        raise
    return result


# @intent:INT-0079 Generate writes a machine folder (cfg copy, hardware.json, ini, hal) from a profile
def _backup(configs_dir: Path) -> Optional[Path]:
    """The old ``configs/`` as ``configs.previous/`` (replacing an older
    one) before a regenerate replaces it; ``None`` for a new machine."""
    import shutil

    if not configs_dir.is_dir():
        return None
    backup = configs_dir.with_name(configs_dir.name + ".previous")
    if backup.exists():
        shutil.rmtree(backup)
    shutil.copytree(configs_dir, backup, symlinks=True)
    return backup


# @intent:INT-0079 Generate writes a machine folder (cfg copy, hardware.json, ini, hal) from a profile
def _restore(backup: Path, configs_dir: Path) -> None:
    """A regenerate that failed while writing: the old files back."""
    import shutil

    logger.error("Writing %s failed — restoring the previous configs from %s", configs_dir, backup)
    if configs_dir.exists():
        shutil.rmtree(configs_dir)
    shutil.copytree(backup, configs_dir, symlinks=True)


# @intent:INT-0079 Generate writes a machine folder (cfg copy, hardware.json, ini, hal) from a profile
def _write_machine(
    configs_dir: Path, configs_rel: str, machine_name: str, target_folder: str, source: Path,
    payload: Dict[str, Any], axes: Any, hal_text: str, mcu_sidecar_files: Dict[str, str],
) -> "GenerateResult":
    """Every file of the machine, into the cleared ``configs_dir``."""
    # [input_pin] edges: halui MDI commands calling generated subroutines.
    input_commands = InputPinHalMapper.mdi_commands(HardwareRecords.input_pins(payload))
    # Marlin's heater / fan M-codes need nothing here: they are user
    # M-code programs in machine_config/m_codes/ (USER_M_PATH), see
    # marlin_mcodes. M600 (> M199) is a REMAP to m_codes/m600.ngc.
    filament_change = HardwareRecords.filament_change(payload)
    ams = HardwareRecords.ams(payload)
    from core import filament_contract

    remaps = [*([M600_REMAP] if filament_change else []), *(filament_contract.REMAPS if ams else [])] or None

    # 1. Verbatim source copy (provenance).
    (configs_dir / "machine.cfg").write_bytes(source.read_bytes())

    # 2. The real runtime contract.
    (configs_dir / "hardware.json").write_text(
        json.dumps(payload, indent=2) + "\n", encoding="utf-8"
    )

    # 3. The live INI — including PID sections for every PID heater
    # (machine.hal's `setp PID-<id>.KP [<SECTION>]PID_KP` lines are
    # ini-var references; without this they resolve to nothing).
    (configs_dir / "machine.ini").write_text(
        render_ini_template(
            machine_name,
            axes,
            payload.get("tools"),
            [c.ini_line for c in input_commands],
            corexy=payload.get("kinematics") == "corexy",
            # NO_FORCE_HOMING: the routine, or a Z homed on the probe,
            # moves before every joint is homed.
            homing_override=HardwareRecords.homing_override(payload) is not None
            or HardwareRecords.z_virtual_endstop(payload) is not None,
            remaps=remaps,
            filament_change=filament_change,
            ams=ams,
            io_steppers=HardwareRecords.io_steppers(payload),
            shaper_types=JointShapeHalMapper.ini_shaper_types(payload),
            base_thread=BASE_PERIOD_REF in hal_text,
        ),
        encoding="utf-8",
    )

    # 4. The real compiled wiring (motion/spindle/heaters), plus the
    # MCU sidecars (Remora config.txt, VFD serial .ini) compiled above.
    (configs_dir / "machine.hal").write_text(hal_text, encoding="utf-8")

    # 4b. One file per MCU that needed one — keyed by MCU id (see
    # module docstring) so a second Remora board never overwrites the
    # first board's config.txt.
    sidecar_files = [
        f"{configs_rel}/{filename}" for filename in sorted(mcu_sidecar_files)
    ]
    for filename, content in mcu_sidecar_files.items():
        (configs_dir / filename).write_text(content, encoding="utf-8")

    # 4b'. One subroutine per [input_pin] edge with G-code.
    for command in input_commands:
        subroutines = configs_dir / SUBROUTINES_DIR
        subroutines.mkdir(exist_ok=True)
        (subroutines / command.file_name).write_text(command.file_content, encoding="utf-8")
        sidecar_files.append(f"{configs_rel}/{SUBROUTINES_DIR}/{command.file_name}")

    # 4c. The compensation component loads the active bed mesh at start:
    # a first-time [bed_mesh] machine gets a flat one.
    if HardwareRecords.bed_mesh(payload) is not None:
        get_bed_mesh_service().ensure_active(payload)

    # 5. custom.hal always loads webgui and sources the file below —
    # regenerated every time so a repo-layout change (e.g. a venv
    # path change) is never stale.
    (configs_dir / "custom.hal").write_text(
        CUSTOM_HAL_TEMPLATE.format(python=_posix(_VENV_PYTHON), main=_posix(_MACHINE_MAIN)),
        encoding="utf-8",
    )

    # 6. webgui_connections.hal — seeded with real spindle/heater
    # bindings every time, like every other generated file (or, if
    # this machine declares neither, the static header alone). No
    # longer preserved across a regenerate — see the module docstring.
    (configs_dir / "webgui_connections.hal").write_text(
        _render_webgui_connections_starter(payload), encoding="utf-8"
    )

    # 7. Referenced by machine.ini but not part of the "artifacts a
    # profile drives" story — empty placeholders so LinuxCNC has
    # something to load.
    (configs_dir / "postgui_call_list.hal").write_text(
        POSTGUI_CALL_LIST_TEMPLATE, encoding="utf-8"
    )
    (configs_dir / "tool.tbl").write_text(TOOL_TABLE_TEMPLATE, encoding="utf-8")

    files = [
        f"{configs_rel}/{name}"
        for name in GENERATED_FILES
        if (configs_dir / name).exists()
    ] + sidecar_files
    logger.info(
        "Generated machine templates for '%s' under %s", machine_name, configs_rel
    )
    return GenerateResult(
        machine=machine_name, target_folder=target_folder, files=files
    )


__all__ = [
    "GENERATED_FILES",
    "GenerateResult",
    "MachineExistsError",
    "MachineInvalidError",
    "MainMachineProtectedError",
    "generate_machine_templates",
    "resolve_machine_configs_dir",
]
