"""A Remora motor's step rate caps its speed, and on CoreXY the path speed.

The layer shift on a CoreXY deck: remora-spi at PRU_base_freq 20000 allows
20 kHz per motor (250 mm/s at 80 steps/mm), a CoreXY motor runs at X ± Y,
and a 45° top-surface line at 250 mm/s asked one motor for 354 mm/s —
LinuxCNC only checked the X / Y limits, the motor fell behind by the
following error and caught up when the head slowed down."""
from __future__ import annotations

import json
import math
import re

import pytest

from MachineConfigParser import InvalidValueError, MachineConfigParser, UndefinedKeywordError
from services.halcompiler import compile_machine_hal
from services.machineconfig import AxisBuilder, AxisMappingPolicy
from services.machineconfig.hardware_json_generator import build_hardware_json
from services.machinetemplates.ini_template_generator import render_ini_template

PROFILE = open("tests/fixtures/profiles/corexy_can_extruder.cfg").read()
MOTOR_CAP = 0.9 * 20_000 / 80          # 225 mm/s: the step rate with its margin


def _axes(cfg: str):
    graph = MachineConfigParser().parse_string(cfg)
    return AxisBuilder(graph, policy=AxisMappingPolicy.SPLIT_INTO_MULTIPLE_JOINTS).build()


def _traj(ini: str, key: str) -> str:
    traj = ini.split("[TRAJ]", 1)[1].split("\n[", 1)[0]
    match = re.search(rf"^{key} = (\S+)$", traj, re.M)
    assert match, traj
    return match.group(1)


def test_an_axis_is_capped_at_its_motors_step_rate():
    axes = {a.letter: a for a in _axes(PROFILE)}
    # [machine] max_velocity 300 > 225: the motor could not do it anyway
    assert axes["X"].max_velocity == pytest.approx(MOTOR_CAP)
    assert axes["X"].joints[0].motor_max_velocity == pytest.approx(MOTOR_CAP)
    # Z (15 mm/s) is under its cap: unchanged
    assert axes["Z"].max_velocity == 15.0


def test_corexy_caps_the_path_speed_at_the_motor_over_root_two():
    ini = render_ini_template("t", _axes(PROFILE), corexy=True)
    assert float(_traj(ini, "MAX_LINEAR_VELOCITY")) == pytest.approx(MOTOR_CAP / math.sqrt(2), abs=1e-3)


def test_cartesian_path_speed_is_the_fastest_axis():
    ini = render_ini_template("t", _axes(PROFILE.replace("kinematics: corexy", "kinematics: cartesian")))
    assert float(_traj(ini, "MAX_LINEAR_VELOCITY")) == pytest.approx(MOTOR_CAP)


def test_step_rate_raises_the_driver_limit_not_the_base_thread():
    cfg = PROFILE.replace("PRU_base_freq: 20000", "PRU_base_freq: 20000\nstep_rate: 40000")
    payload = json.loads(json.dumps(build_hardware_json(MachineConfigParser().parse_string(cfg), "m")))
    assert payload["mcus"][0]["step_rate"] == 40000

    from services.halcompiler.HalAssembler import HalAssembler
    config = json.loads(HalAssembler(payload).assemble().files["config_mcu.txt"])
    assert config["Threads"] == [{"Thread": "Base", "Frequency": 20000}]   # the G0 keeps 20 kHz
    assert "loadrt remora-spi PRU_base_freq=40000" in compile_machine_hal(payload)

    axes = {a.letter: a for a in _axes(cfg)}
    assert axes["X"].joints[0].motor_max_velocity == pytest.approx(0.9 * 40_000 / 80)


def test_without_step_rate_the_driver_keeps_the_base_thread():
    payload = json.loads(json.dumps(build_hardware_json(MachineConfigParser().parse_string(PROFILE), "m")))
    assert "step_rate" not in payload["mcus"][0]
    assert "loadrt remora-spi PRU_base_freq=20000" in compile_machine_hal(payload)


@pytest.mark.parametrize("value", ["5000", "200000"])
def test_step_rate_range(value):
    with pytest.raises(InvalidValueError):
        MachineConfigParser().parse_string(PROFILE.replace("PRU_base_freq: 20000", f"step_rate: {value}"))


def test_step_rate_only_on_remora_spi():
    cfg = PROFILE.replace("canbus_uuid: 0123456789ab", "canbus_uuid: 0123456789ab\nstep_rate: 40000")
    with pytest.raises((InvalidValueError, UndefinedKeywordError)):
        MachineConfigParser().parse_string(cfg)


def test_arc_blending_is_tuned_for_short_segments():
    ini = render_ini_template("t", _axes(PROFILE), corexy=True)
    # LinuxCNC 2.9 reads ARC_BLEND_KINK_RATIO (not ..._TANGENT_KINK_RATIO, the HAL pin's name)
    assert _traj(ini, "ARC_BLEND_KINK_RATIO") == "0.1"
    assert _traj(ini, "ARC_BLEND_OPTIMIZATION_DEPTH") == "200"
    assert _traj(ini, "ARC_BLEND_GAP_CYCLES") == "1"
    assert "RS274NGC_STARTUP_CODE = G64 P0.05 Q0.02" in ini
