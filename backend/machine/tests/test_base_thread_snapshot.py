"""Tests for the base-thread snapshot endpoint.

The snapshot endpoint (``GET /api/v1/base-thread/snapshot``) is
the dashboard's "base thread" — a single 1 Hz round-trip that
bundles every slow stream (program progress, temperature sensors,
tool list) into one payload so the browser only pays one HTTP
request per second regardless of how many panels are mounted.

These tests pin the contract the dashboard depends on:

* the response shape mirrors ``BaseThreadSnapshotResponse``,
* offline (``get_machine_stat() is None``) returns the safe
  zeroed payload without raising,
* the line-count cache populates ``progress.total_lines``,
* ``current_line`` advances while the interpreter is reading,
* sensors / tools mirror the individual endpoint shapes,
* after ``unload`` the progress block reverts to zeros.
"""
from __future__ import annotations

import importlib
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import hardware.Connection as connection_mod
from hardware.mock.test_helpers.mock_helpers import (
    reset_program_state,
    reseed_from_hardware_json,
    seed_spindle_actual,
    seed_temperature,
)


# ---------------------------------------------------------------------- #
# Helpers                                                                 #
# ---------------------------------------------------------------------- #


def _reset_mock_program_state() -> None:
    """Reset the mock's program lifecycle fields to the "no program" baseline."""
    reset_program_state()


def _reset_line_count_cache() -> None:
    """Drop the line-count cache so each test starts from a clean slate."""
    from services.program.line_count_cache import unregister_all

    unregister_all()


def _point_hardware_config_at(monkeypatch, tmp_path) -> None:
    """Point :class:`HardwareConfigService` at ``tmp_path``.

    Replaces the historical
    ``monkeypatch.setattr(config_mapper, "_PROJECT_ROOT", tmp_path)``
    seam — the tools module's loader no longer exposes a module-
    level ``_PROJECT_ROOT``; the seam is the
    :class:`HardwareConfigService` constructor's ``repo_root`` arg.
    """
    from services.machine.HardwareConfigService import HardwareConfigService

    original_init = HardwareConfigService.__init__

    def _init(self, active_path=None, repo_root=None):
        return original_init(
            self,
            active_path=active_path,
            repo_root=repo_root if repo_root is not None else tmp_path,
        )

    monkeypatch.setattr(HardwareConfigService, "__init__", _init)


def _isolated_program_root(
    tmp_path: Path, monkeypatch, filename: str = "test.gcode"
) -> Path:
    """Point the program service at ``tmp_path`` and seed a gcode file."""
    from services import domain_file_services, reset_service_cache

    monkeypatch.setattr(
        domain_file_services.paths, "NC_FILES_DIR", tmp_path
    )
    reset_service_cache()

    target = tmp_path / filename
    target.write_text("G28\nG1 X0 Y0 F1500\nM30\n", encoding="utf-8")
    return target


def _base_thread_app(tmp_data_root) -> tuple[FastAPI, object]:
    """Build a minimal FastAPI app that mounts every module the
    snapshot endpoint depends on.

    The snapshot endpoint touches the program, temperature, and
    tools modules so we boot all three via the registry's
    ``boot(app)`` call. ``tmp_data_root`` becomes the active
    data root for module services (settings, programs, etc.).

    The flat ``base_thread`` router lives outside the module
    registry, so we ``include_router`` it explicitly — mirroring
    what ``backend/main.py`` does at boot.
    """
    from routers import BaseThreadRouter as base_thread_router

    app = FastAPI()
    for module_name in ("program", "temperature", "tools"):
        app.include_router(
            importlib.import_module(f"routers.{module_name}").router
        )
    app.include_router(base_thread_router.router)
    return app, None


def _import_setup(module_name: str):
    """Import a module's ``setup()`` factory by name."""
    import importlib

    module = importlib.import_module(f"modules.{module_name}.module")
    return module.setup()


# ---------------------------------------------------------------------- #
# Offline / safety                                                        #
# ---------------------------------------------------------------------- #





def test_snapshot_timestamp_is_iso8601_utc(
    tmp_data_root, clean_env, monkeypatch, tmp_path
):
    """The snapshot's ``timestamp`` must be an ISO-8601 UTC string
    ending in ``Z`` so the frontend can use it to detect a stalled
    poll without parsing locale-dependent formats.
    """
    _point_hardware_config_at(monkeypatch, tmp_path)
    _reset_mock_program_state()
    _reset_line_count_cache()

    app, _ = _base_thread_app(tmp_data_root)
    client = TestClient(app)
    body = client.get("/api/v1/base-thread/snapshot").json()
    ts = body["timestamp"]
    # Format: ``2026-08-12T12:34:56.789012Z``
    assert ts.endswith("Z")
    assert "T" in ts


# ---------------------------------------------------------------------- #
# Tool telemetry overlay                                                   #
# ---------------------------------------------------------------------- #


def _bare_base_thread_app(tmp_data_root) -> FastAPI:
    """Minimal helper used by the snapshot-mode tests below.

    Mirrors :func:`_base_thread_app` minus the ``program`` /
    ``temperature`` / ``tools`` module boot — those tests only assert
    on the *presence* of fields, not their contents, so the flat
    ``base_thread`` router alone is enough.
    """
    from routers import BaseThreadRouter

    app = FastAPI()
    app.include_router(BaseThreadRouter.router)
    return app


def test_snapshot_default_mode_returns_all_fields(
    tmp_data_root, clean_env, monkeypatch, tmp_path
):
    """Omitting ``?mode=`` (legacy default) returns every field —
    backward compatibility for the dashboard's existing 1 Hz poll.
    """
    _point_hardware_config_at(monkeypatch, tmp_path)
    _reset_mock_program_state()
    _reset_line_count_cache()

    app = _bare_base_thread_app(tmp_data_root)
    client = TestClient(app)

    body = client.get("/api/v1/base-thread/snapshot").json()
    assert set(body.keys()) == {
        "progress",
        "sensors",
        "tools",
        "timestamp",
        "axis",
        "mcus",
        "speed_override",
        "io",
        "leds",
        "print_tuning",  # "ace" only with an ACE Pro
    }


def test_snapshot_mode_all_equivalent_to_default(
    tmp_data_root, clean_env, monkeypatch, tmp_path
):
    """``?mode=all`` must produce the same key set as the legacy
    default — the explicit form for callers that want to advertise
    they want the full payload.
    """
    _point_hardware_config_at(monkeypatch, tmp_path)
    _reset_mock_program_state()
    _reset_line_count_cache()

    app = _bare_base_thread_app(tmp_data_root)
    client = TestClient(app)

    body = client.get("/api/v1/base-thread/snapshot?mode=all").json()
    assert set(body.keys()) == {
        "progress",
        "sensors",
        "tools",
        "timestamp",
        "axis",
        "mcus",
        "speed_override",
        "io",
        "leds",
        "print_tuning",  # "ace" only with an ACE Pro
    }






def test_snapshot_mode_invalid_value_returns_422(
    tmp_data_root, clean_env, monkeypatch
):
    """Unknown mode values must be rejected with ``422 Unprocessable
    Entity`` so callers catch typos early instead of silently
    receiving an empty payload.
    """
    _reset_mock_program_state()
    _reset_line_count_cache()

    app = _bare_base_thread_app(tmp_data_root)
    client = TestClient(app)

    resp = client.get("/api/v1/base-thread/snapshot?mode=garbage")
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert "garbage" in detail
    # Valid values are echoed in the error so the caller knows what
    # they could have asked for.
    assert "static" in detail
    assert "base" in detail





def test_snapshot_carries_io_and_leds_so_the_dashboard_needs_no_own_polls(
    tmp_data_root, clean_env, monkeypatch, tmp_path
):
    _point_hardware_config_at(monkeypatch, tmp_path)
    _reset_mock_program_state()
    _reset_line_count_cache()
    client = TestClient(_bare_base_thread_app(tmp_data_root))
    body = client.get("/api/v1/base-thread/snapshot?mode=base").json()
    assert set(body["io"]) >= {"fans", "outputs", "inputs"}
    assert isinstance(body["leds"], list)
    static = client.get("/api/v1/base-thread/snapshot?mode=static").json()
    # the static tier: the I/O rows (ids, an output's pwm / scale), no values
    assert "leds" not in static and set(static["io"]) >= {"fans", "outputs", "inputs"}


def test_the_base_tier_carries_only_live_values(
    tmp_data_root, clean_env, monkeypatch, tmp_path
):
    """No ids / types (the keys and the static tier have them), no axis
    entries (all static), a heater's values once (sensors), not again in
    tools; the static tier has what the base tier leaves out."""
    _point_hardware_config_at(monkeypatch, tmp_path)
    _reset_mock_program_state()
    _reset_line_count_cache()
    from dtos.sensors.TemperatureDto import TemperatureStateDto
    from dtos.tools.ExtruderDto import ExtruderStateDTO
    from dtos.tools.HeaterDto import HeaterStateDTO
    from services.machine.BaseThreadService import get_base_thread_service

    hotend = HeaterStateDTO(id="extruder", target_temperature=210, actual_temperature=205, max_temp=280)
    bed = HeaterStateDTO(id="heater_bed", target_temperature=60, actual_temperature=59, max_temp=120)
    service = get_base_thread_service()
    monkeypatch.setattr(service.temperature_service, "get_states",
                        lambda: [hotend, bed, TemperatureStateDto(id="host", actual_temperature=48)])
    monkeypatch.setattr(service.tool_service, "get_states",
                        lambda: [ExtruderStateDTO(id="extruder", heater=hotend, position=1.5), bed])
    client = TestClient(_bare_base_thread_app(tmp_data_root))
    base = client.get("/api/v1/base-thread/snapshot?mode=base").json()
    assert base["sensors"] == {"extruder": {"target": 210, "actual": 205}, "heater_bed": {"target": 60, "actual": 59},
                               "host": {"actual": 48}}
    assert base["tools"] == {"extruder": {"position": 1.5}}
    assert "axis" not in base
    for sensor in base["sensors"].values():
        assert "id" not in sensor and "type" not in sensor and "min_temp" not in sensor
    for tool in base.get("tools", {}).values():
        assert "id" not in tool and "type" not in tool and "heater" not in tool
    static = client.get("/api/v1/base-thread/snapshot?mode=static").json()
    for sid, sensor in static["sensors"].items():
        assert sensor["id"] == sid and "type" in sensor and "actual" not in sensor
    full = client.get("/api/v1/base-thread/snapshot").json()
    for sid, sensor in full["sensors"].items():
        assert sensor["id"] == sid and "actual" in sensor


def test_snapshot_carries_print_tuning_and_the_ams(
    tmp_data_root, clean_env, monkeypatch, tmp_path
):
    """No ``GET /api/v1/print-tuning`` / ``GET /api/v1/ams`` any more: the
    snapshot's base tier carries both (the AMS only when configured)."""
    _point_hardware_config_at(monkeypatch, tmp_path)
    _reset_mock_program_state()
    _reset_line_count_cache()
    import services.filament.AmsService as ams_module
    from models.AmsModels import AmsStateResponse

    class FakeAms:
        configured = True

        def state(self):
            return AmsStateResponse(configured=self.configured, connected=True)

    ams = FakeAms()
    monkeypatch.setattr(ams_module, "get_ams_service", lambda: ams)
    client = TestClient(_bare_base_thread_app(tmp_data_root))
    body = client.get("/api/v1/base-thread/snapshot?mode=base").json()
    assert {"z_offset", "flow", "objects"} <= set(body["print_tuning"])
    assert body["ams"]["configured"] and body["ams"]["connected"]
    static = client.get("/api/v1/base-thread/snapshot?mode=static").json()
    assert "print_tuning" not in static and "ams" not in static
    ams.configured = False
    assert "ams" not in client.get("/api/v1/base-thread/snapshot?mode=base").json()
