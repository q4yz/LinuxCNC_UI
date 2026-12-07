"""Bed mesh files (`.agent/component/bed_mesh.md` § 4), shared by the
system service (list / edit / activate) and the machine backend (writes a
probed mesh).

``bed_meshes/<name>.txt``: one ``x y z`` line per point on a regular
grid, row by row, X fastest — LinuxCNC's ``gridprobe.ngc`` order, single
spaces (the ``compensation`` component reads it with ``delimiter=" "``).
The active copy, ``bed_mesh_active.txt``, starts with ``# mesh: <name>``.
"""
from __future__ import annotations

from pathlib import Path
from typing import Sequence

ACTIVE_HEADER = "# mesh: "


# @intent:INT-0033 Bed meshes are plain x y z grid files in gridprobe order
def format_grid(xs: Sequence[float], ys: Sequence[float], z: Sequence[Sequence[float]]) -> str:
    return "".join(
        f"{x:g} {y:g} {z[row][col]:.4f}\n" for row, y in enumerate(ys) for col, x in enumerate(xs)
    )


# @intent:INT-0033 Bed meshes are plain x y z grid files in gridprobe order
def write_mesh(
    name: str, xs: Sequence[float], ys: Sequence[float], z: Sequence[Sequence[float]],
    meshes_dir: Path, active_file: Path | None = None,
) -> Path:
    """Save ``bed_meshes/<name>.txt``; with ``active_file`` also make it
    the active mesh. Returns the mesh file."""
    text = format_grid(xs, ys, z)
    meshes_dir.mkdir(parents=True, exist_ok=True)
    path = meshes_dir / f"{name}.txt"
    path.write_text(text, encoding="utf-8")
    if active_file is not None:
        active_file.parent.mkdir(parents=True, exist_ok=True)
        active_file.write_text(ACTIVE_HEADER + name + "\n" + text, encoding="utf-8")
    return path


# @intent:INT-0033 Bed meshes are plain x y z grid files in gridprobe order
def shift_mesh_file(path: Path, delta: float) -> bool:
    """Add ``delta`` (mm) to every Z height in a mesh file (preserving
    comments / ``# mesh:`` header). Returns ``True`` when shifted."""
    if abs(delta) < 1e-6 or not path.exists():
        return False
    lines = path.read_text(encoding="utf-8").splitlines()
    out: list[str] = []
    shifted = False
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            out.append(line)
            continue
        parts = stripped.split()
        if len(parts) != 3:
            out.append(line)
            continue
        try:
            z = float(parts[2]) + delta
        except ValueError:
            out.append(line)
            continue
        out.append(f"{parts[0]} {parts[1]} {z:.4f}")
        shifted = True
    if not shifted:
        return False
    tmp = path.with_suffix(".txt.tmp")
    tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
    tmp.replace(path)
    return True


# @intent:INT-0033 Bed meshes are plain x y z grid files in gridprobe order
def shift_active_mesh(meshes_dir: Path, active_file: Path, delta: float) -> bool:
    """Shift ``bed_mesh_active.txt`` (and its named copy in ``bed_meshes/``,
    when present) by ``delta`` mm. Returns ``True`` when shifted."""
    if abs(delta) < 1e-6 or not active_file.exists():
        return False
    try:
        first_line = active_file.read_text(encoding="utf-8").splitlines()[0]
    except (OSError, IndexError):
        first_line = ""
    if not shift_mesh_file(active_file, delta):
        return False
    if first_line.startswith(ACTIVE_HEADER):
        name = first_line[len(ACTIVE_HEADER):].strip()
        if name and "/" not in name and "\\" not in name and ".." not in name:
            named = meshes_dir / f"{name}.txt"
            if named.exists():
                shift_mesh_file(named, delta)
    return True


__all__ = ["ACTIVE_HEADER", "format_grid", "shift_active_mesh", "shift_mesh_file", "write_mesh"]
