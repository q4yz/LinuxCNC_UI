"""``G29`` — level the machine (`.agent/component/bed_mesh.md` § 5,
`z_tilt.md`): ``Z_TILT_ADJUST`` when it has ``[z_tilt]``, then
``BED_MESH_CALIBRATE`` when it has ``[bed_mesh]``. A print's start
G-code ``G29`` (``PrintStartService``) and MDI ``G29`` run it.
"""
from __future__ import annotations

import logging
import threading
from typing import Any, Optional

from exceptions import BaseAPIException, ConflictError
from hardware import get_stat_channel
from hardware.Connection import stoppable_sequence
from services.machine.ConsoleLogger import LogLevel, get_console_logger

logger = logging.getLogger("backend.services.motion.LevelingService")

_worker: Optional[threading.Thread] = None
_lock = threading.Lock()


# @intent:INT-0065 Probing, Z tilt, bed mesh and leveling share one MDI probing routine
def level(stat: Any, tilt: bool = True, mesh_too: bool = True, adaptive: Optional[bool] = None,
          what: str = "G29") -> Optional[str]:
    """Run whatever the machine has, on the calling worker; the reason it
    stopped, or ``None`` (also when there is nothing to do — logged).
    ``tilt`` / ``mesh_too``: which of the two (a file's own
    ``Z_TILT_ADJUST`` / ``BED_MESH_CALIBRATE``); ``adaptive``: the mesh
    over the loaded print's area only, ``None``: ``[bed_mesh] adaptive``."""
    from services.motion.BedMeshProbeService import BedMeshError, get_bed_mesh_probe_service
    from services.motion.ZTiltService import ZTiltError, get_z_tilt_service

    console = get_console_logger()
    z_tilt, mesh = get_z_tilt_service(), get_bed_mesh_probe_service()
    do_tilt = tilt and z_tilt.settings() is not None
    do_mesh = mesh_too and mesh.settings() is not None
    if not (do_tilt or do_mesh):
        missing = " and no ".join(n for n, asked in (("[z_tilt]", tilt), ("[bed_mesh]", mesh_too)) if asked)
        console.log_event(f"{what} skipped: this machine has no {missing}.", level=LogLevel.WARNING, source="CMD")
        return None
    try:
        if do_tilt:
            console.log_event(f"{what}: Z_TILT_ADJUST.", level=LogLevel.INFO, source="CMD")
            z_tilt.run(stat)
        if do_mesh:
            if adaptive is None:
                # [bed_mesh] adaptive: a print's own G29 probes only its area
                adaptive = bool((mesh.settings() or {}).get("adaptive"))
            console.log_event(f"{what}: BED_MESH_CALIBRATE{' ADAPTIVE=1' if adaptive else ''}.",
                              level=LogLevel.INFO, source="CMD")
            mesh.run(stat, adaptive=adaptive)
    except (ZTiltError, BedMeshError) as exc:
        return str(exc)
    except BaseAPIException as exc:
        return str(exc.detail)
    return None


# @intent:INT-0065 Probing, Z tilt, bed mesh and leveling share one MDI probing routine
def is_running() -> bool:
    return _worker is not None and _worker.is_alive()


# @intent:INT-0065 Probing, Z tilt, bed mesh and leveling share one MDI probing routine
def start(busy: bool = False) -> None:
    """MDI ``G29``: :func:`level` on a worker thread."""
    global _worker
    if busy:
        raise ConflictError("A macro, the homing routine or probing is running.")
    with _lock:
        if is_running():
            raise ConflictError("Leveling is already running.")

        # @intent:INT-0065 Probing, Z tilt, bed mesh and leveling share one MDI probing routine
        @stoppable_sequence()
        def run() -> None:
            reason = level(get_stat_channel())
            if reason is not None:
                get_console_logger().log_event(f"G29 aborted: {reason}", level=LogLevel.ERROR, source="CMD")

        _worker = threading.Thread(target=run, name="leveling", daemon=True)
        _worker.start()


__all__ = ["is_running", "level", "start"]
