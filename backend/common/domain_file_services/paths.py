"""Shared paths for the domain file services."""
import json
from pathlib import Path
from typing import Optional

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
_PROJECT_ROOT = _BACKEND_ROOT.parent

#: Repository root — the single source of truth for any generator
#: that needs to emit an absolute, deployment-location-independent
#: path (e.g. the machine template generator's ``PROGRAM_PREFIX`` /
#: ``USER_M_PATH`` INI value).
PROJECT_ROOT = _PROJECT_ROOT

MACHINE_CONFIG_DIR = _PROJECT_ROOT / "machine_config"
PROFILES_DIR = MACHINE_CONFIG_DIR / "profiles"
MACHINES_DIR = MACHINE_CONFIG_DIR / "machines"
NC_FILES_DIR = _PROJECT_ROOT / "nc_files"
M_CODES_DIR = MACHINE_CONFIG_DIR / "m_codes"
#: The operator's own M-codes: LinuxCNC looks here before ``M_CODES_DIR``.
USER_M_CODES_DIR = M_CODES_DIR / "user"
MACROS_DIR = _PROJECT_ROOT / "macros"

#: Bed meshes (``x y z`` per line, gridprobe format), one file per mesh,
#: and the copy of the selected one the ``compensation`` HAL component
#: reads (``BedMeshHalMapper``) — its first line names the mesh.
BED_MESHES_DIR = MACHINE_CONFIG_DIR / "bed_meshes"
ACTIVE_BED_MESH_FILE = MACHINE_CONFIG_DIR / "bed_mesh_active.txt"

#: The single UI settings document (flat ``{key: value}``). Written only
#: by the system service (``core.UiSettingsStore``); other processes
#: read it by key via ``core.ui_settings_reader``.
UI_SETTINGS_FILE = _BACKEND_ROOT / "data" / "settings.json"

#: Progress of the last system update — written by ``scripts/update.sh``
#: (through ``scripts/update_status.py``), read by the system service's
#: ``GET /api/v1/system/update/status``. The script is the only party
#: that knows when the update is really finished.
UPDATE_STATUS_FILE = _BACKEND_ROOT / "data" / "update_status.json"

#: The print statistics: one row per job (``services.program.JobHistory``).
JOB_HISTORY_DB = _BACKEND_ROOT / "data" / "job_history.db"

#: Timelapses: one folder per print, its frames and the video
#: (``services.camera.TimelapseService``).
TIMELAPSE_DIR = _BACKEND_ROOT / "data" / "timelapse"

#: The 3D models of the machine's parts for the 3D viewer
#: (``MachineModelFileService``).
MACHINE_MODELS_DIR = _BACKEND_ROOT / "data" / "machine_models"

#: The system update script and the log it appends to.
UPDATE_SCRIPT = _PROJECT_ROOT / "scripts" / "update.sh"
UPDATE_LOG_FILE = _PROJECT_ROOT / "update.log"

#: Runtime logs. LinuxCNC's own console goes to ``linuxcnc_console.log``
#: (``MachineLifecycleService``); each UI backend writes its own
#: application log (``core.ui_log``) so the two never mix.
LOGS_DIR = _PROJECT_ROOT / "logs"
UI_SYSTEM_LOG_FILE = LOGS_DIR / "ui_system.log"
UI_MACHINE_LOG_FILE = LOGS_DIR / "ui_machine.log"

#: Name of the persisted default-machine pointer file, sibling of
#: ``machines/`` (see ``system.services.MachineLifecycleService``,
#: which is the only writer — this module only ever reads it).
_DEFAULT_MACHINE_FILE_NAME = "default_machine.json"


# @intent:INT-0133 Shared paths for the domain file services
def _read_default_machine_name(machine_config_dir: Path) -> Optional[str]:
    """Best-effort read of the persisted default machine's name.

    Pure filesystem read — no import of ``MachineLifecycleService``
    (which lives in the system app) so this stays callable from the
    machine backend without crossing the app boundary. Returns
    ``None`` on any error (missing file, malformed JSON, no machine
    selected yet); callers already treat "no hardware.json" as the
    graceful-empty case.
    """
    path = machine_config_dir / _DEFAULT_MACHINE_FILE_NAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    name = data.get("default_machine") if isinstance(data, dict) else None
    return name if isinstance(name, str) and name else None


# @intent:INT-0133 Shared paths for the domain file services
def default_machine_hardware_json(repo_root: Optional[Path] = None) -> Path:
    """Resolve the persisted default machine's ``hardware.json``.

    ``machine_config/active/`` and ``machine_config/ready_for_deploy/``
    are gone — a machine's config lives directly under
    ``machine_config/machines/<name>/`` (``config/`` for a hand-laid
    out machine, ``configs/`` for the template generator's output;
    both are checked, first match wins, mirroring
    ``MachineLifecycleService.machine_ini``'s resolution).

    Returns a path even when no default machine is selected yet, or
    the file doesn't exist — every caller here already treats a
    missing ``hardware.json`` as the graceful "return empty" case
    rather than an error.
    """
    root = Path(repo_root) if repo_root is not None else PROJECT_ROOT
    machine_config_dir = root / "machine_config"
    machines_dir = machine_config_dir / "machines"

    name = _read_default_machine_name(machine_config_dir)
    if not name:
        return machines_dir / "__no_default_machine__" / "config" / "hardware.json"

    base = machines_dir / name
    for relative in ("config/hardware.json", "configs/hardware.json"):
        candidate = base / relative
        if candidate.is_file():
            return candidate
    return base / "config" / "hardware.json"
