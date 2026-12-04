"""Unit tests for M5 Feature 13 exception hardening in backend/system."""
from __future__ import annotations

import importlib
import logging
import sys
import types
from contextlib import contextmanager

import pytest

from exceptions import NotFoundError
from services import MachineAutostart, SlicerUploadService, UiSettingsService


@contextmanager
def _ensure_mcp_and_httpx_for_import():
    """Install minimal ``httpx`` and ``mcp`` stubs ONLY when the real packages
    are absent in the local environment, cleaning up on exit."""
    installed: list[str] = []

    def _need(pkg: str) -> bool:
        if pkg in sys.modules:
            return False
        try:
            importlib.import_module(pkg)
            return False
        except ImportError:
            return True

    if _need("httpx"):
        httpx_mod = types.ModuleType("httpx")
        sys.modules["httpx"] = httpx_mod
        installed.append("httpx")

    if _need("mcp"):
        mcp_mod = types.ModuleType("mcp")
        mcp_types = types.ModuleType("mcp.types")
        mcp_server = types.ModuleType("mcp.server")
        mcp_lowlevel = types.ModuleType("mcp.server.lowlevel")
        mcp_stream = types.ModuleType("mcp.server.streamable_http_manager")

        class Server:
            pass

        class StreamableHTTPSessionManager:
            pass

        mcp_lowlevel.Server = Server
        mcp_stream.StreamableHTTPSessionManager = StreamableHTTPSessionManager
        mcp_mod.types = mcp_types

        for name, mod in [
            ("mcp", mcp_mod),
            ("mcp.types", mcp_types),
            ("mcp.server", mcp_server),
            ("mcp.server.lowlevel", mcp_lowlevel),
            ("mcp.server.streamable_http_manager", mcp_stream),
        ]:
            sys.modules[name] = mod
            installed.append(name)

    try:
        yield
    finally:
        for name in reversed(installed):
            sys.modules.pop(name, None)


class _FakeSettings:
    def __init__(self, behavior):
        self._behavior = behavior

    def read(self, key: str):
        return self._behavior(key)


# --------------------------------------------------------------------------- #
# 1. AgentMcpService.actions_allowed                                          #
# --------------------------------------------------------------------------- #


def test_agent_mcp_actions_allowed_unset_returns_true_without_warning(monkeypatch, caplog):
    with _ensure_mcp_and_httpx_for_import():
        from services.AgentMcpService import actions_allowed

        for exc_cls in (NotFoundError, KeyError):
            monkeypatch.setattr(
                UiSettingsService,
                "get_ui_settings_service",
                lambda cls=exc_cls: _FakeSettings(lambda _k: (_ for _ in ()).throw(cls("missing"))),
            )
            caplog.clear()
            with caplog.at_level(logging.WARNING, logger="backend.system.mcp"):
                assert actions_allowed() is True
            assert caplog.records == []


def test_agent_mcp_actions_allowed_reads_explicit_bools(monkeypatch):
    with _ensure_mcp_and_httpx_for_import():
        from services.AgentMcpService import actions_allowed

        monkeypatch.setattr(
            UiSettingsService,
            "get_ui_settings_service",
            lambda: _FakeSettings(lambda _k: True),
        )
        assert actions_allowed() is True

        monkeypatch.setattr(
            UiSettingsService,
            "get_ui_settings_service",
            lambda: _FakeSettings(lambda _k: False),
        )
        assert actions_allowed() is False


def test_agent_mcp_actions_allowed_fails_closed_with_warning_on_unexpected_error(monkeypatch, caplog):
    with _ensure_mcp_and_httpx_for_import():
        from services.AgentMcpService import ALLOW_ACTIONS_KEY, actions_allowed

        monkeypatch.setattr(
            UiSettingsService,
            "get_ui_settings_service",
            lambda: _FakeSettings(lambda _k: (_ for _ in ()).throw(RuntimeError("corrupt store"))),
        )
        with caplog.at_level(logging.WARNING, logger="backend.system.mcp"):
            assert actions_allowed() is False

        assert any(
            ALLOW_ACTIONS_KEY in r.message and "corrupt store" in r.message
            for r in caplog.records
        )


# --------------------------------------------------------------------------- #
# 2. MachineAutostart.autostart_enabled                                       #
# --------------------------------------------------------------------------- #


def test_machine_autostart_enabled_unset_silent_and_unexpected_logs_warning(monkeypatch, caplog):
    for exc_cls in (NotFoundError, KeyError):
        monkeypatch.setattr(
            UiSettingsService,
            "get_ui_settings_service",
            lambda cls=exc_cls: _FakeSettings(lambda _k: (_ for _ in ()).throw(cls("missing"))),
        )
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="backend.system.autostart"):
            assert MachineAutostart.autostart_enabled() is True
        assert caplog.records == []

    monkeypatch.setattr(
        UiSettingsService,
        "get_ui_settings_service",
        lambda: _FakeSettings(lambda _k: (_ for _ in ()).throw(RuntimeError("disk error"))),
    )
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="backend.system.autostart"):
        assert MachineAutostart.autostart_enabled() is True

    assert any(
        MachineAutostart.AUTOSTART_KEY in r.message and "disk error" in r.message
        for r in caplog.records
    )


# --------------------------------------------------------------------------- #
# 3. SlicerUploadService._setting_on                                          #
# --------------------------------------------------------------------------- #


def test_slicer_upload_setting_on_unset_silent_and_unexpected_logs_warning(monkeypatch, caplog):
    svc = SlicerUploadService.SlicerUploadService

    for exc_cls in (NotFoundError, LookupError):
        monkeypatch.setattr(
            UiSettingsService,
            "get_ui_settings_service",
            lambda cls=exc_cls: _FakeSettings(lambda _k: (_ for _ in ()).throw(cls("missing"))),
        )
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="backend.system.slicer_upload"):
            assert svc._setting_on("slicer.allow_start") is False
        assert caplog.records == []

    monkeypatch.setattr(
        UiSettingsService,
        "get_ui_settings_service",
        lambda: _FakeSettings(lambda _k: True),
    )
    assert svc._setting_on("slicer.allow_start") is True

    monkeypatch.setattr(
        UiSettingsService,
        "get_ui_settings_service",
        lambda: _FakeSettings(lambda _k: False),
    )
    assert svc._setting_on("slicer.allow_start") is False

    monkeypatch.setattr(
        UiSettingsService,
        "get_ui_settings_service",
        lambda: _FakeSettings(lambda _k: (_ for _ in ()).throw(RuntimeError("io error"))),
    )
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="backend.system.slicer_upload"):
        assert svc._setting_on("slicer.allow_start") is False

    assert any(
        "slicer.allow_start" in r.message and "io error" in r.message
        for r in caplog.records
    )
