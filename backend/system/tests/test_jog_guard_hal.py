"""The realtime jog guard's nets, and the base thread only where it is used."""
from __future__ import annotations

import re

from domain_file_services.paths import MACROS_DIR
from services.halcompiler import compile_machine_hal, render_webgui_connections
from tests.test_hal_compiler_golden import PAYLOAD as PARPORT
from tests.test_hal_compiler_golden_remora import PAYLOAD as REMORA


def _signals(text: str) -> dict[str, set[str]]:
    signals: dict[str, set[str]] = {}
    for line in re.findall(r"^net (.+)$", text, re.M):
        name, *pins = line.split("#")[0].split()
        signals.setdefault(name, set()).update(p for p in pins if p not in ("=>", "<="))
    return signals


def test_the_guard_reaches_motion():
    payload = {**REMORA, "estop": REMORA.get("estop") or {}}
    hal, webgui = compile_machine_hal(payload), render_webgui_connections(payload)
    signals = _signals(hal + "\n" + webgui)
    pins = {pin: name for name, members in signals.items() for pin in members}
    for a, b in [
        ("webgui.jog-heartbeat", "jog-guard-alive.in"),
        ("webgui.jog-halt", "jog-guard-alive.reset"),
        ("jog-guard-alive.out-not", "jog-guard-stale.in0"),
        ("webgui.jog-active", "jog-guard-stale.in1"),
        ("jog-guard-stale.out", "motion.jog-stop"),
        ("webgui.estop", "jog-guard-cut.in1"),
        ("jog-guard-enable.out", "motion.enable"),
    ]:
        assert pins[a] == pins[b], (a, b)
    for name in ("alive", "stale", "moving", "grace", "cut", "enable"):
        assert hal.count(f"addf jog-guard-{name} servo-thread") == 1


def test_base_thread_only_for_software_steps():
    assert "BASE_PERIOD" not in compile_machine_hal(REMORA)
    assert "base_period_nsec=[EMCMOT]BASE_PERIOD" in compile_machine_hal(PARPORT)


def test_no_probe_macro_mixes_work_and_machine_coordinates():
    for path in MACROS_DIR.glob("probe_*.ngc"):
        text = re.sub(r"\(.*?\)", "", path.read_text(encoding="utf-8"))
        assert "G53" not in text and "#542" not in text, path.name
