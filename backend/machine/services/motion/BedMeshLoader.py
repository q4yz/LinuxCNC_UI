"""Loads the active bed mesh into the realtime ``bedmesh`` component
(Remora-m8p ``LinuxCNC/Components/BedMesh``, ``BedMeshHalMapper``).

``machine_config/bed_mesh_active.txt`` (``x y z`` per point, row by row,
X fastest; the system service activates a mesh by writing it, a probed
mesh is written there too) is the truth. A worker checks it every
:data:`POLL_S`: when it changed, or when the component has no mesh (it
was just loaded with LinuxCNC), the points go in one per servo period
(``load-index`` / ``load-value``, toggle ``load-strobe``, wait for
``load-ack``), then the grid and a ``commit``: the component takes the
whole mesh over at once and ramps to it, so loading never jumps Z.

Nothing happens on a machine without the component (no ``[bed_mesh]``).
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

from domain_file_services import paths
from hardware.Connection import read_hal_pin

logger = logging.getLogger("backend.services.motion.BedMeshLoader")

COMPONENT = "bed-mesh"
#: the component's grid (bedmesh.comp MAXP)
MAX_POINTS = 400
POLL_S = 1.0
ACK_TIMEOUT_S = 0.5


class MeshFileError(ValueError):
    """The mesh file is not a regular grid the component can hold."""


@dataclass(frozen=True)
class Grid:
    xs: List[float]
    ys: List[float]
    z: List[float]  # row by row, X fastest


# @intent:INT-0065 Probing, Z tilt, bed mesh and leveling share one MDI probing routine
def parse_mesh(text: str) -> Grid:
    """``x y z`` lines (``#`` comments) -> the regular grid."""
    points = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) != 3:
            raise MeshFileError(f"not 'x y z': {line!r}")
        points.append(tuple(float(p) for p in parts))
    xs = sorted({round(p[0], 6) for p in points})
    ys = sorted({round(p[1], 6) for p in points})
    if len(xs) < 2 or len(ys) < 2:
        raise MeshFileError("a mesh needs at least 2 x 2 points")
    if len(xs) * len(ys) != len(points):
        raise MeshFileError(f"not a regular grid ({len(points)} points for {len(xs)} x {len(ys)})")
    if len(points) > MAX_POINTS:
        raise MeshFileError(f"{len(points)} points: the component holds {MAX_POINTS}")
    heights = {(round(p[0], 6), round(p[1], 6)): p[2] for p in points}
    try:
        z = [heights[(x, y)] for y in ys for x in xs]
    except KeyError as exc:
        raise MeshFileError(f"point {exc} missing") from exc
    for axis in (xs, ys):
        steps = [b - a for a, b in zip(axis, axis[1:])]
        if max(steps) - min(steps) > 1e-3 * max(1.0, max(steps)):
            raise MeshFileError("the grid is not evenly spaced")
    return Grid(xs=xs, ys=ys, z=z)


class BedMeshLoader:
    def __init__(
        self,
        active_file: Optional[Path] = None,
        read_pin: Callable[[str], object] = read_hal_pin,
        pins: Optional[object] = None,
    ) -> None:
        self._file = Path(active_file or paths.ACTIVE_BED_MESH_FILE)
        self._read = read_pin
        self._pins = pins
        self._strobe = False
        self._commit = False
        self._loaded_mtime: Optional[float] = None
        self._bad_mtime: Optional[float] = None
        self._stop = threading.Event()
        self._worker: Optional[threading.Thread] = None

    # @intent:INT-0065 Probing, Z tilt, bed mesh and leveling share one MDI probing routine
    def _bed_mesh_pins(self):
        if self._pins is None:
            from services.motion.BedMeshService import get_bed_mesh_service

            self._pins = get_bed_mesh_service()._bed_mesh_pins()
        return self._pins

    # -- one load ----------------------------------------------------------

    # @intent:INT-0065 Probing, Z tilt, bed mesh and leveling share one MDI probing routine
    def _wait(self, pin: str, value: bool) -> bool:
        deadline = time.monotonic() + ACK_TIMEOUT_S
        while bool(self._read(f"{COMPONENT}.{pin}")) != value:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.001)
        return True

    # @intent:INT-0065 Probing, Z tilt, bed mesh and leveling share one MDI probing routine
    def load(self, grid: Grid) -> bool:
        """Put ``grid`` into the component; ``True`` when it took it."""
        pins = self._bed_mesh_pins()
        # continue from what the component acknowledged last
        self._strobe = bool(self._read(f"{COMPONENT}.load-ack"))
        self._commit = bool(self._read(f"{COMPONENT}.commit-ack"))
        for index, value in enumerate(grid.z):
            pins.load_index.set_value(index)
            pins.load_value.set_value(float(value))
            self._strobe = not self._strobe
            pins.load_strobe.set_value(self._strobe)
            if not self._wait("load-ack", self._strobe):
                logger.warning("bed mesh: the component did not take point %d", index)
                return False
        pins.nx.set_value(len(grid.xs))
        pins.ny.set_value(len(grid.ys))
        pins.x_min.set_value(grid.xs[0])
        pins.x_max.set_value(grid.xs[-1])
        pins.y_min.set_value(grid.ys[0])
        pins.y_max.set_value(grid.ys[-1])
        self._commit = not self._commit
        pins.commit.set_value(self._commit)
        if not self._wait("commit-ack", self._commit):
            logger.warning("bed mesh: the component did not take the mesh")
            return False
        return bool(self._read(f"{COMPONENT}.valid"))

    # @intent:INT-0065 Probing, Z tilt, bed mesh and leveling share one MDI probing routine
    def check_once(self) -> Optional[str]:
        """Load the active file when it changed or the component has none;
        what happened (``None``: nothing to do)."""
        valid = self._read(f"{COMPONENT}.valid")
        if valid is None:
            return None  # no bedmesh component on this machine
        try:
            mtime = self._file.stat().st_mtime
        except OSError:
            return None  # no active mesh
        if (valid and mtime == self._loaded_mtime) or mtime == self._bad_mtime:
            return None
        try:
            grid = parse_mesh(self._file.read_text(encoding="utf-8"))
        except (OSError, MeshFileError) as exc:
            self._bad_mtime = mtime  # not again until the file changes
            logger.error("bed mesh: %s: %s", self._file.name, exc)
            return f"bad mesh file: {exc}"
        if self.load(grid):
            self._loaded_mtime = mtime
            logger.info("bed mesh: %d x %d points loaded into the realtime component", len(grid.xs), len(grid.ys))
            return "loaded"
        return "not taken"

    # -- the worker --------------------------------------------------------

    # @intent:INT-0065 Probing, Z tilt, bed mesh and leveling share one MDI probing routine
    def start(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        self._stop.clear()
        self._worker = threading.Thread(target=self._run, name="bed-mesh-loader", daemon=True)
        self._worker.start()

    # @intent:INT-0065 Probing, Z tilt, bed mesh and leveling share one MDI probing routine
    def stop(self) -> None:
        self._stop.set()

    # @intent:INT-0065 Probing, Z tilt, bed mesh and leveling share one MDI probing routine
    def _run(self) -> None:
        while not self._stop.wait(POLL_S):
            try:
                self.check_once()
            except Exception as exc:  # noqa: BLE001 - keep watching
                logger.warning("bed mesh loader: %s", exc)


_loader: Optional[BedMeshLoader] = None


# @intent:INT-0065 Probing, Z tilt, bed mesh and leveling share one MDI probing routine
def get_bed_mesh_loader() -> BedMeshLoader:
    global _loader
    if _loader is None:
        _loader = BedMeshLoader()
    return _loader


__all__ = ["BedMeshLoader", "Grid", "MeshFileError", "get_bed_mesh_loader", "parse_mesh"]
