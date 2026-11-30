"""machine.hal and webgui_connections.hal together: every realtime component
is ``loadrt``-ed once per session (a second ``loadrt sum2`` fails "already
exists" and its instances never appear). rc14 loaded Pause & Inspect's
``sum2`` / ``conv_bit_float`` again in webgui_connections.hal: on a CoreXY
machine (``sum2``) or one with a heater fan (``conv_bit_float``) LinuxCNC
aborted ("function 'inspect-z-lift-conv' not found")."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from MachineConfigParser import MachineConfigParser
from services.halcompiler import compile_machine_hal, render_webgui_connections
from services.machineconfig.hardware_json_generator import build_hardware_json

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "profiles"


def _profiles() -> list[Path]:
    found = sorted((REPO_ROOT / "machine_config" / "profiles").glob("*.cfg")) + sorted(FIXTURES.glob("*.cfg"))
    return [p for p in found if _payload(p).get("mcus")]  # a profile without a board does not compile


def _payload(profile: Path) -> dict[str, Any]:
    return json.loads(json.dumps(build_hardware_json(MachineConfigParser().parse(profile), profile.stem)))


@pytest.mark.parametrize("profile", _profiles(), ids=lambda p: p.name)
def test_each_component_is_loaded_once(profile: Path):
    payload = _payload(profile)
    machine = compile_machine_hal(payload).splitlines()
    webgui = render_webgui_connections(payload).splitlines()
    # webgui_connections.hal only nets (it is sourced after machine.hal)
    assert not [l for l in webgui if l.startswith(("loadrt", "addf"))], "webgui_connections.hal loads components"
    loads = [l.split()[1] for l in machine if l.startswith("loadrt ") and not l.startswith("loadrt [")]
    twice = sorted({c for c in loads if loads.count(c) > 1})
    assert not twice, f"loaded more than once: {twice}"
    # every instance a net / addf in webgui_connections.hal uses exists in machine.hal
    instances = {n for l in machine if l.startswith("loadrt ") for n in re.findall(r"names=([^\s]+)", l)[0:1] for n in n.split(",")}
    for line in webgui:
        for comp in re.findall(r"\b(inspect-z-lift-conv|z-babystep-sum|z-eoffset-counts)\.", line):
            assert comp in instances, f"{comp} is used in webgui_connections.hal but not loaded"


def test_corexy_sum2_and_pause_inspect_share_one_loadrt():
    corexy = next((p for p in _profiles() if "corexy" in p.read_text(encoding="utf-8").lower()), None)
    if corexy is None:
        pytest.skip("no CoreXY profile")
    machine = compile_machine_hal(_payload(corexy)).splitlines()
    sum2 = [l for l in machine if l.startswith("loadrt sum2 ")]
    assert len(sum2) == 1 and "corexy-" in sum2[0] and "z-babystep-sum" in sum2[0]
