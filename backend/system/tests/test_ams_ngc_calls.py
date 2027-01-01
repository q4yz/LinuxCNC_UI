"""Every call between the AMS M-codes' NGC files matches: REMAP words, sub
arguments, INI keys, HAL pins, user M-codes. LinuxCNC reports a mismatch only
when the line runs ("Named parameter #<p> not defined")."""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
from core import filament_contract as contract
from core import motion_io
from services.machinetemplates.ini_template_generator import _AMS_NGC_KEYS

M_CODES = Path(__file__).resolve().parents[3] / "machine_config" / "m_codes"
FILES = sorted([*M_CODES.glob("ams_*.ngc"), *M_CODES.glob("io_*.ngc"), M_CODES / "on_abort.ngc"])
SUBS = {path.stem for path in FILES}
#: ngc -> the words its REMAP passes as #<letter>
REMAPPED = {"ams_change": "P", **{ngc: spec for _, ngc, spec in contract.OP_CODES.values()}}
INI = {
    "AMS": {*(key.upper() for key in _AMS_NGC_KEYS), "CUTTER", "SLOTS", "MIN_EXTRUDE_TEMP"},
    "MOTION_IO": {line.split(" = ")[0] for line in motion_io.ini_lines() if " = " in line},
}


def _code(path: Path) -> str:
    text = re.sub(r";.*", "", path.read_text(encoding="utf-8"))
    return re.sub(r"\((?:MSG|DEBUG|ABORT),[^)]*\)", "", text)


def _arguments(rest: str) -> int:
    count = depth = 0
    for char in rest:
        if char == "[":
            count += depth == 0
            depth += 1
        elif char == "]":
            depth -= 1
    assert depth == 0, rest
    return count


def _numbered(code: str) -> int:
    """The highest ``#1``..``#30`` a sub reads: its argument count."""
    return max((int(n) for n in re.findall(r"#(\d+)", code) if int(n) <= 30), default=0)


def test_every_remap_has_its_file():
    assert set(REMAPPED) <= SUBS
    for ngc, spec in REMAPPED.items():
        assert any(line.endswith(f" ngc={ngc}") and (f"argspec={spec} " in line if spec else "argspec" not in line)
                   for line in contract.REMAPS)


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_sub_is_named_like_its_file_and_calls_match(path: Path):
    code = _code(path)
    assert re.search(rf"^o<{path.stem}> sub$", code, re.M) and re.search(rf"^o<{path.stem}> endsub", code, re.M)
    for name, rest in re.findall(r"o<(\w+)> call(.*)", code):
        assert name in SUBS, f"{path.name} calls o<{name}>, which does not exist"
        assert _arguments(rest) == _numbered(_code(M_CODES / f"{name}.ngc")), f"{path.name}: o<{name}> call{rest}"
        assert "#<p>" not in _code(M_CODES / f"{name}.ngc"), f"o<{name}> reads its REMAP's #<p>, so nothing may call it"


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_every_parameter_is_defined(path: Path):
    code = _code(path)
    if path.stem in REMAPPED:
        assert _numbered(code) == 0, "a REMAP passes its words as #<letter>, not #1"
    known = {letter.lower() for letter in REMAPPED.get(path.stem, "")}
    for line in code.splitlines():
        assigned = re.match(r"\s*#<([a-z]\w*)> = ", line)
        reads = line[assigned.end():] if assigned else line
        for name in re.findall(r"#<([a-z]\w*)>", reads):
            assert name in known, f"{path.name}: #<{name}> is read before it is set"
        if assigned:
            known.add(assigned.group(1))
    for section, key in re.findall(r"#<_ini\[(\w+)\](\w+)>", code):
        assert key in INI[section], f"{path.name}: [{section}]{key} is not in machine.ini"
    for pin in re.findall(r"#<_hal\[([^\]]+)\]>", code):
        assert pin == f"webgui.{contract.PIN_CURRENT}"


def test_loading_records_the_slot_and_switches_the_assist_on():
    feed, unload = _code(M_CODES / "ams_feed_slot.ngc"), _code(M_CODES / "ams_unload.ngc")
    assert re.findall(rf"{contract.RECORD_CODE} P(\S+)", feed) == ["-2", "#<slot>"]
    assert re.findall(rf"{contract.RECORD_CODE} P(\S+)", unload) == ["-2", "-1"]
    for name in ("ams_change", "ams_load"):
        code = _code(M_CODES / f"{name}.ngc")
        assert "o<ams_feed_slot> call [#<slot>] [1]" in code
        assert code.rindex("o<ams_follow> call [#<slot>]") > code.index("o<ams_feed_slot> call")
    assert os.access(M_CODES / contract.RECORD_CODE, os.X_OK)


def test_a_cold_nozzle_is_refused_before_the_first_move():
    code = _code(M_CODES / "ams_change.ngc")
    assert code.index("[AMS]MIN_EXTRUDE_TEMP") < code.index("M70") < code.index("G1 A-2")
    # a preview has no live temperature, and an older machine.ini no limit
    assert "o<guard> if [#<_task> EQ 1 AND EXISTS[#<_ini[AMS]MIN_EXTRUDE_TEMP>]]" in code


def test_a_failed_unload_says_what_failed():
    text = (M_CODES / "ams_unload.ngc").read_text(encoding="utf-8")
    assert re.search(r"\(DEBUG, AMS unload: the motor .*#<_io_move_error_code>", text)
    assert re.search(r"\(MSG, AMS unload: .*toolhead sensor", text)
