"""BedMeshLoader: bed_mesh_active.txt -> the realtime bedmesh component."""
from __future__ import annotations

import os

import pytest

from services.motion.BedMeshLoader import BedMeshLoader, MeshFileError, parse_mesh

MESH = "# mesh: default\n" + "".join(
    f"{x:g} {y:g} {0.001 * x + 0.002 * y:.4f}\n" for y in (10, 100, 190) for x in (10, 60, 110, 160)
)


class Pin:
    def __init__(self, comp, name):
        self.comp, self.name = comp, name

    def set_value(self, value):
        self.comp.write(self.name, value)


class FakeComponent:
    """bedmesh.comp's protocol, one servo period per write."""

    def __init__(self):
        self.pins = {"load-ack": False, "commit-ack": False, "valid": False}
        self.inputs = {}
        self.stage, self.grid = {}, None

    def write(self, name, value):
        self.inputs[name] = value
        if name == "load-strobe" and value != self.pins["load-ack"]:
            self.stage[self.inputs["load-index"]] = self.inputs["load-value"]
            self.pins["load-ack"] = value
        if name == "commit" and value != self.pins["commit-ack"]:
            nx, ny = self.inputs["nx"], self.inputs["ny"]
            self.grid = (nx, ny, [self.stage[k] for k in range(nx * ny)],
                         self.inputs["x-min"], self.inputs["x-max"], self.inputs["y-min"], self.inputs["y-max"])
            self.pins["valid"] = True
            self.pins["commit-ack"] = value

    def read(self, pin):
        return self.pins.get(pin.split(".", 1)[1])


def _loader(tmp_path, comp, text=MESH):
    active = tmp_path / "bed_mesh_active.txt"
    active.write_text(text)
    pins = type("Pins", (), {n: Pin(comp, n.replace("_", "-")) for n in (
        "load_index", "load_value", "load_strobe", "nx", "ny", "x_min", "x_max", "y_min", "y_max", "commit")})()
    return BedMeshLoader(active_file=active, read_pin=comp.read, pins=pins), active


def test_parse_a_regular_grid():
    grid = parse_mesh(MESH)
    assert grid.xs == [10, 60, 110, 160] and grid.ys == [10, 100, 190]
    assert grid.z[1] == pytest.approx(0.001 * 60 + 0.002 * 10)  # row by row, X fastest
    with pytest.raises(MeshFileError):
        parse_mesh("0 0 0\n10 0 0\n0 10 0\n")  # 3 points: not a grid
    with pytest.raises(MeshFileError):
        parse_mesh("0 0 0\n10 0 0\n")  # one row


def test_loads_into_the_component_and_again_only_when_the_file_changes(tmp_path):
    comp = FakeComponent()
    loader, active = _loader(tmp_path, comp)
    assert loader.check_once() == "loaded"
    nx, ny, z, x0, x1, y0, y1 = comp.grid
    assert (nx, ny, x0, x1, y0, y1) == (4, 3, 10, 160, 10, 190)
    assert z == parse_mesh(MESH).z
    assert loader.check_once() is None  # unchanged
    active.write_text(MESH.replace("0.0300", "0.0400"))
    os.utime(active, (1, 1))
    assert loader.check_once() == "loaded"


def test_reloads_when_the_component_comes_up_empty(tmp_path):
    comp = FakeComponent()
    loader, _ = _loader(tmp_path, comp)
    loader.check_once()
    comp.pins["valid"] = False  # LinuxCNC restarted: a fresh component
    assert loader.check_once() == "loaded"


def test_nothing_without_the_component(tmp_path):
    loader = BedMeshLoader(active_file=tmp_path / "bed_mesh_active.txt", read_pin=lambda pin: None, pins=object())
    assert loader.check_once() is None


def test_a_bad_file_is_reported_once(tmp_path):
    comp = FakeComponent()
    loader, _ = _loader(tmp_path, comp, "0 0 0\n10 0 0\n")
    assert loader.check_once().startswith("bad mesh file")
    assert comp.grid is None
    assert loader.check_once() is None  # not again every second
