"""Unit tests for M5 Feature 13 exception hardening in backend/machine."""
from __future__ import annotations

import asyncio
import importlib
import logging
import subprocess
import sys
import types
from contextlib import contextmanager
from types import SimpleNamespace

import pytest


@contextmanager
def _ensure_httpx_for_import():
    """Install a minimal ``httpx`` stub ONLY if ``httpx`` is not installed,
    restoring ``sys.modules`` cleanly on exit."""
    if "httpx" in sys.modules:
        yield
        return
    try:
        importlib.import_module("httpx")
        yield
        return
    except ImportError:
        pass

    stub = types.ModuleType("httpx")

    class HTTPError(Exception):
        pass

    class ConnectError(HTTPError):
        pass

    class TimeoutException(HTTPError):
        pass

    class Timeout:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs

    class BasicAuth:
        def __init__(self, username: str, password: str):
            self.username = username
            self.password = password

    class DigestAuth(BasicAuth):
        pass

    class AsyncClient:
        def __init__(self, *args, **kwargs):
            self.closed = False

        async def aclose(self):
            self.closed = True

    class Response:
        pass

    stub.HTTPError = HTTPError
    stub.ConnectError = ConnectError
    stub.TimeoutException = TimeoutException
    stub.Timeout = Timeout
    stub.BasicAuth = BasicAuth
    stub.DigestAuth = DigestAuth
    stub.AsyncClient = AsyncClient
    stub.Response = Response

    sys.modules["httpx"] = stub
    try:
        yield
    finally:
        # Remove stub and any modules imported purely under the stub so
        # we do not leak fake modules into unrelated tests.
        sys.modules.pop("httpx", None)


# --------------------------------------------------------------------------- #
# 1. SharedMjpegProxy.start                                                   #
# --------------------------------------------------------------------------- #


def test_shared_mjpeg_proxy_start_propagates_cancelled_error_and_evicts(monkeypatch):
    with _ensure_httpx_for_import():
        from services.camera import SharedMjpegProxy as smp

        closed = []

        class FakeClient:
            def __init__(self, *args, **kwargs):
                pass

            async def aclose(self):
                closed.append(True)

        async def cancel_open(*args, **kwargs):
            raise asyncio.CancelledError()

        monkeypatch.setattr(smp.httpx, "AsyncClient", FakeClient)
        monkeypatch.setattr(smp, "send_with_auth_challenge", cancel_open)

        url = "http://camera.local/stream"
        proxy = smp.SharedMjpegProxy(url)
        smp.MjpegFanout._proxies[url] = proxy
        try:
            with pytest.raises(asyncio.CancelledError):
                asyncio.run(proxy.start())

            assert closed == [True]
            assert proxy._start_error is None
            assert url not in smp.MjpegFanout._proxies
        finally:
            smp.MjpegFanout._proxies.pop(url, None)


def test_shared_mjpeg_proxy_start_caches_exception_and_logs_redacted_warning(monkeypatch, caplog):
    with _ensure_httpx_for_import():
        from services.camera import SharedMjpegProxy as smp

        closed = []

        class FakeClient:
            def __init__(self, *args, **kwargs):
                pass

            async def aclose(self):
                closed.append(True)

        async def fail_open(*args, **kwargs):
            raise RuntimeError("connect refused")

        monkeypatch.setattr(smp.httpx, "AsyncClient", FakeClient)
        monkeypatch.setattr(smp, "send_with_auth_challenge", fail_open)

        url = "http://admin:supersecret@camera.local/stream"
        proxy = smp.SharedMjpegProxy(url)

        with caplog.at_level(logging.WARNING, logger="backend.services.SharedMjpegProxy"):
            asyncio.run(proxy.start())

        assert closed == [True]
        assert isinstance(proxy._start_error, RuntimeError)
        assert any("connect refused" in r.message for r in caplog.records)
        assert all("supersecret" not in r.message for r in caplog.records)

        async def consume():
            async for _ in proxy.subscribe():
                pass

        with pytest.raises(RuntimeError, match="connect refused"):
            asyncio.run(consume())


def test_shared_mjpeg_proxy_start_caches_mjpeg_proxy_error(monkeypatch):
    with _ensure_httpx_for_import():
        from services.camera import SharedMjpegProxy as smp
        from services.camera.MjpegProxy import MjpegProxyError

        class FakeClient:
            def __init__(self, *args, **kwargs):
                pass

            async def aclose(self):
                pass

        async def fail_auth(*args, **kwargs):
            raise MjpegProxyError("auth required")

        monkeypatch.setattr(smp.httpx, "AsyncClient", FakeClient)
        monkeypatch.setattr(smp, "send_with_auth_challenge", fail_auth)

        proxy = smp.SharedMjpegProxy("http://camera.local/stream")
        asyncio.run(proxy.start())
        assert isinstance(proxy._start_error, MjpegProxyError)

        async def consume():
            async for _ in proxy.subscribe():
                pass

        with pytest.raises(MjpegProxyError, match="auth required"):
            asyncio.run(consume())


# --------------------------------------------------------------------------- #
# 2. UstreamerSupervisor._terminate_locked                                    #
# --------------------------------------------------------------------------- #


def test_ustreamer_terminate_escalates_to_kill_on_timeout_and_logs_second_failure(caplog):
    from services.camera.UstreamerSupervisor import UstreamerSupervisor

    sup = UstreamerSupervisor()
    events = []

    class StubProc:
        def poll(self):
            return None

        def terminate(self):
            events.append("terminate")

        def kill(self):
            events.append("kill")

        def wait(self, timeout=None):
            events.append(("wait", timeout))
            raise subprocess.TimeoutExpired(cmd="ustreamer", timeout=timeout)

    sup._procs["cam0"] = StubProc()
    with caplog.at_level(logging.DEBUG, logger="backend.camera_service"):
        sup._terminate_locked("cam0")

    assert events == ["terminate", ("wait", 2.0), "kill", ("wait", 1.0)]
    assert any("wait after kill failed" in r.message for r in caplog.records)


def test_ustreamer_terminate_does_not_kill_on_non_timeout_error(caplog):
    from services.camera.UstreamerSupervisor import UstreamerSupervisor

    sup = UstreamerSupervisor()
    events = []

    class StubProc:
        def poll(self):
            return None

        def terminate(self):
            events.append("terminate")

        def kill(self):
            events.append("kill")

        def wait(self, timeout=None):
            events.append(("wait", timeout))
            raise RuntimeError("unexpected wait error")

    sup._procs["cam0"] = StubProc()
    with caplog.at_level(logging.DEBUG, logger="backend.camera_service"):
        sup._terminate_locked("cam0")

    assert events == ["terminate", ("wait", 2.0)]
    assert "kill" not in events
    assert any("unexpected wait error" in r.message for r in caplog.records)


# --------------------------------------------------------------------------- #
# 3. camera_detection._stable_links                                           #
# --------------------------------------------------------------------------- #


def test_stable_links_skips_oserror_with_debug_and_propagates_runtime_error(monkeypatch, caplog):
    from services.camera import camera_detection

    def raise_perm(_pattern):
        raise PermissionError("sandboxed")

    monkeypatch.setattr(camera_detection.glob, "glob", raise_perm)
    with caplog.at_level(logging.DEBUG, logger="backend.services.camera_detection"):
        assert camera_detection._stable_links() == {}
    assert any("sandboxed" in r.message for r in caplog.records)

    def raise_runtime(_pattern):
        raise RuntimeError("unexpected bug")

    monkeypatch.setattr(camera_detection.glob, "glob", raise_runtime)
    with pytest.raises(RuntimeError, match="unexpected bug"):
        camera_detection._stable_links()


# --------------------------------------------------------------------------- #
# 4. routers/camera._safe_host                                                #
# --------------------------------------------------------------------------- #


def test_camera_router_safe_host_handles_valid_and_value_error():
    with _ensure_httpx_for_import():
        from routers.camera import _safe_host

        assert _safe_host("http://192.168.1.50:8080/stream") == "192.168.1.50"
        malformed = "http://[::1"
        assert _safe_host(malformed) == malformed[:48]


# --------------------------------------------------------------------------- #
# 5. ProbeCalibrateService.snapshot                                           #
# --------------------------------------------------------------------------- #


def test_probe_calibrate_snapshot_logs_debug_on_stat_error(monkeypatch, caplog):
    from services.calibration import ProbeCalibrateService as pcs_mod
    from services.calibration.ProbeCalibrateService import ProbeCalibrateService, Session

    svc = ProbeCalibrateService()
    svc.session = Session(trigger_z=1.25, offsets=SimpleNamespace(x=10.0, y=-5.0))

    class BrokenStat:
        def poll(self):
            raise RuntimeError("linuxcnc offline")

    monkeypatch.setattr(pcs_mod, "get_stat_channel", lambda: BrokenStat())
    with caplog.at_level(logging.DEBUG, logger="backend.services.calibration.ProbeCalibrateService"):
        snap = svc.snapshot()

    assert snap["session"] is True
    assert snap["trigger_z"] == 1.25
    assert "nozzle_z" not in snap
    assert any("linuxcnc offline" in r.message for r in caplog.records)


# --------------------------------------------------------------------------- #
# 6. TimelapseService.tick                                                    #
# --------------------------------------------------------------------------- #


def test_timelapse_tick_logs_debug_when_enabled_callback_raises(tmp_path, monkeypatch, caplog):
    from services.camera import TimelapseService as tl_mod
    from services.camera.TimelapseService import TimelapseService

    fake_job = SimpleNamespace(file="part.ngc", path=tmp_path / "part.ngc", started_at=0.0)
    monkeypatch.setattr(tl_mod, "get_job_tracker", lambda: SimpleNamespace(current=lambda: fake_job))

    def bad_enabled():
        raise RuntimeError("settings unavailable")

    svc = TimelapseService(root=tmp_path, enabled=bad_enabled)
    with caplog.at_level(logging.DEBUG, logger="backend.services.camera.TimelapseService"):
        asyncio.run(svc.tick())

    assert svc._rec is None
    assert any("settings unavailable" in r.message for r in caplog.records)


# --------------------------------------------------------------------------- #
# 7. AmsService._read and AmsService.state sensor                             #
# --------------------------------------------------------------------------- #


def test_ams_service_read_and_sensor_log_debug_on_error(caplog):
    from services.filament.AmsService import AmsService

    class BrokenPin:
        def get_value(self):
            raise RuntimeError("hal detached")

    with caplog.at_level(logging.DEBUG, logger="backend.filament.ams_service"):
        assert AmsService._read(BrokenPin()) is None

    assert any("hal detached" in r.message for r in caplog.records)

    def broken_sensor(_name: str) -> bool:
        raise RuntimeError("sensor read failed")

    caplog.clear()
    svc = AmsService(sensor=broken_sensor)
    svc.config = SimpleNamespace(
        slots=[0, 1, 2, 3],
        toolhead_sensor="toolhead_pin",
        hub_sensor=None,
        buffer=None,
    )
    svc.changer = SimpleNamespace(
        current=-1,
        step="",
    )
    svc.client = None

    with caplog.at_level(logging.DEBUG, logger="backend.filament.ams_service"):
        resp = svc.state()

    assert resp.configured is True
    assert resp.toolhead_sensor is None
    assert any("sensor read failed" in r.message for r in caplog.records)


# --------------------------------------------------------------------------- #
# 8. StateService.get_state and get_state_snapshot                            #
# --------------------------------------------------------------------------- #


def test_state_service_logs_debug_when_stat_poll_raises(monkeypatch, caplog):
    from services.machine import StateService as ss_mod
    from services.machine.StateService import MachineState, StateService

    class BrokenStat:
        def poll(self):
            raise RuntimeError("nml channel closed")

    monkeypatch.setattr(ss_mod, "get_stat_channel", lambda: BrokenStat())
    svc = StateService()

    with caplog.at_level(logging.DEBUG, logger="backend.services.machine.StateService"):
        assert svc.get_state() == MachineState.OFFLINE
        snap = svc.get_state_snapshot()

    assert snap.state == MachineState.OFFLINE
    assert any("get_state poll failed" in r.message for r in caplog.records)
    assert any("get_state_snapshot failed" in r.message for r in caplog.records)
