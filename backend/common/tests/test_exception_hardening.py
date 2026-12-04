"""Unit tests for M5 exception hardening (common) and gcode_converter split."""
from __future__ import annotations

import logging
import sys
import types
import pytest

from core import gcode_converter, gcode_extrusion, gcode_headers
from domain_file_services.ProgramFileService import ProgramFileService
from mappers.ServoThreadStateMapper import ServoThreadStateMapper


# --------------------------------------------------------------------------- #
# Feature 13 — ServoThreadStateMapper.normalize_errors                        #
# --------------------------------------------------------------------------- #


def test_normalize_errors_validation_error_falls_back_to_string():
    bad_dict = {"kind": "not-an-int", "text": "oops"}
    result = ServoThreadStateMapper.normalize_errors([bad_dict])
    assert len(result) == 1
    assert result[0].kind == 0
    assert result[0].text == str(bad_dict)
    assert result[0].time is None


def test_normalize_errors_type_error_falls_back_to_string():
    # Non-string key triggers TypeError on LinuxCNCError(**entry)
    bad_dict = {1: "a", "text": "oops"}
    result = ServoThreadStateMapper.normalize_errors([bad_dict])
    assert len(result) == 1
    assert result[0].kind == 0
    assert result[0].text == str(bad_dict)


def test_normalize_errors_unexpected_runtime_error_propagates(monkeypatch):
    import mappers.ServoThreadStateMapper as mapper_mod

    class BoomError:
        def __init__(self, **kwargs):
            raise RuntimeError("unexpected model failure")

    monkeypatch.setattr(mapper_mod, "LinuxCNCError", BoomError)
    with pytest.raises(RuntimeError, match="unexpected model failure"):
        ServoThreadStateMapper.normalize_errors([{"kind": 1, "text": "err"}])


# --------------------------------------------------------------------------- #
# Feature 13 — ProgramFileService._velocity_extrusion                         #
# --------------------------------------------------------------------------- #


def test_velocity_extrusion_logs_warning_and_returns_false_on_compile_error(monkeypatch, caplog):
    fake_hal_pkg = types.ModuleType("services.halcompiler")
    fake_hal_mod = types.ModuleType("services.halcompiler.HalAssembler")

    class FailingAssembler:
        def __init__(self, payload):
            self.payload = payload

        def velocity_extruder(self):
            raise RuntimeError("broken hal profile")

    fake_hal_mod.HalAssembler = FailingAssembler
    monkeypatch.setitem(sys.modules, "services", sys.modules.get("services") or types.ModuleType("services"))
    monkeypatch.setitem(sys.modules, "services.halcompiler", fake_hal_pkg)
    monkeypatch.setitem(sys.modules, "services.halcompiler.HalAssembler", fake_hal_mod)

    with caplog.at_level(logging.WARNING, logger="backend.domain_file_services.programs"):
        result = ProgramFileService._velocity_extrusion({"machine": "bad"})

    assert result is False
    assert any("broken hal profile" in r.message for r in caplog.records)


# --------------------------------------------------------------------------- #
# Feature 11 — gcode_headers / gcode_extrusion split & facade re-exports      #
# --------------------------------------------------------------------------- #


def test_gcode_converter_facade_reexports_all_public_symbols():
    expected_from_headers = [
        "OBJECTS_MARKER",
        "BOUNDS_MARKER",
        "FILAMENT_MARKER",
        "MAX_OBJECTS",
        "PRESTART_MARKER",
        "PRESTART_STEPS",
        "read_objects",
        "read_filament",
        "read_bounds",
        "read_prestart",
    ]
    for name in expected_from_headers:
        assert getattr(gcode_converter, name) is getattr(gcode_headers, name)

    expected_from_extrusion = [
        "RATIO_HYSTERESIS",
        "RATIO_DRIFT_MM",
        "_path_length",
        "_extrude",
        "_ve_extrude",
        "_ve_zero",
        "_retraction",
    ]
    for name in expected_from_extrusion:
        assert getattr(gcode_converter, name) is getattr(gcode_extrusion, name)

    for name in ("convert", "convert_mdi", "ngc_name", "needs_conversion", "ConversionResult",
                 "MAX_LINE", "A_CLEAR_LINE", "A_ZERO_LINE", "REMAPPED_MCODES"):
        assert hasattr(gcode_converter, name)
        assert name in gcode_converter.__all__


def test_gcode_headers_direct_readers():
    head = "\n".join([
        f'{gcode_headers.PRESTART_MARKER} home level ignored',
        f'{gcode_headers.BOUNDS_MARKER} 10 20 50 60',
        f'{gcode_headers.OBJECTS_MARKER} ["part_a", "part_b"]',
        f'{gcode_headers.FILAMENT_MARKER} 123.4',
    ])
    assert gcode_headers.read_prestart(head) == ["home", "level"]
    assert gcode_headers.read_bounds(head) == (10.0, 20.0, 50.0, 60.0)
    assert gcode_headers.read_objects(head) == ["part_a", "part_b"]
    assert gcode_headers.read_filament(head) == pytest.approx(123.4)


def test_gcode_extrusion_path_length_linear_and_arc():
    state = gcode_converter._State(x=0.0, y=0.0, z=0.0)
    # Linear 3-4-5 triangle
    assert gcode_extrusion._path_length([("X", "3"), ("Y", "4")], state, 1) == pytest.approx(5.0)
    # Quarter-circle CCW (G3) of radius 10: (10, 0) -> (0, 10) centered at (0, 0)
    state_arc = gcode_converter._State(x=10.0, y=0.0, z=0.0)
    arc_len = gcode_extrusion._path_length([("X", "0"), ("Y", "10"), ("I", "-10"), ("J", "0")], state_arc, 3)
    assert arc_len == pytest.approx(5.0 * 3.141592653589793, rel=1e-6)
