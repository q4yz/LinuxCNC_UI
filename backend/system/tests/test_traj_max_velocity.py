"""[TRAJ] MAX_LINEAR_VELOCITY is the fastest linear axis, not the slowest:
LinuxCNC holds every axis to its own MAX_VELOCITY, and the slow Z used to
cap every X/Y move (a printer's walls at Z's 15 mm/s)."""
from __future__ import annotations

import re

from models.machineconfig.LinuxCNCModels import Axis
from services.machinetemplates.ini_template_generator import render_ini_template


def _traj(ini: str, key: str) -> float:
    traj = ini.split("[TRAJ]", 1)[1].split("\n[", 1)[0]
    match = re.search(rf"^{key} = (\S+)$", traj, re.M)
    assert match, traj
    return float(match.group(1))


def test_fastest_linear_axis_sets_the_path_speed() -> None:
    axes = [
        Axis("X", max_velocity=300.0, max_acceleration=3000.0),
        Axis("Y", max_velocity=250.0, max_acceleration=3000.0),
        Axis("Z", max_velocity=15.0, max_acceleration=200.0),
        Axis("A", max_velocity=500.0, max_acceleration=5000.0),
    ]
    ini = render_ini_template("t", axes)
    assert _traj(ini, "MAX_LINEAR_VELOCITY") == 300.0
    # Each axis keeps its own limit.
    assert "MAX_VELOCITY = 15" in ini.split("[AXIS_Z]", 1)[1].split("\n[", 1)[0]


def test_rotary_only_machine_still_gets_a_cap() -> None:
    ini = render_ini_template("t", [Axis("A", max_velocity=90.0)])
    assert _traj(ini, "MAX_LINEAR_VELOCITY") == 90.0
