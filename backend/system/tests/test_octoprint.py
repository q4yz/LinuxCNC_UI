"""The OctoPrint-compatible slicer API (``routers/octoprint.py``): what
OrcaSlicer / PrusaSlicer and Cura's OctoPrint plugin call to send G-code."""
from __future__ import annotations

import threading
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from domain_file_services import ProgramFileService
from routers import octoprint
from services import SlicerUploadService as slicer_module
from services.SlicerUploadService import SlicerUploadService


class _FakeMachine(SlicerUploadService):
    def __init__(self, programs, running=False, load_ok=True):
        super().__init__(programs, machine_backend="http://machine.invalid")
        self.running, self.load_ok, self.loaded = running, load_ok, []
        self.allow_start, self.run_ok, self.started = False, True, []
        self.cycle, self.tokens = False, []

    def machine_running(self):
        return self.running

    def load(self, path, token=""):
        self.loaded.append(path)
        self.tokens.append(token)
        return self.running and self.load_ok

    def start_allowed(self):
        return self.allow_start

    def power_cycle(self):
        return self.cycle

    def _post(self, route, body, what, token=""):  # only the run route reaches here (load is faked)
        self.started.append(route)
        self.tokens.append(token)
        return self.run_ok


@pytest.fixture()
def programs(tmp_path):
    return ProgramFileService(root=tmp_path)


@pytest.fixture()
def service(programs, monkeypatch):
    fake = _FakeMachine(programs)
    monkeypatch.setattr(octoprint, "get_slicer_upload_service", lambda: fake)
    return fake


@pytest.fixture()
def client(service):
    app = FastAPI()
    app.include_router(octoprint.router)
    return TestClient(app)


def _settle(timeout=10.0):
    """Wait for the background conversion and the deferred load / start."""
    import importlib

    programs_module = importlib.import_module("domain_file_services.ProgramFileService")

    deadline = time.monotonic() + timeout
    while any(state["error"] is None for state in programs_module._CONVERSIONS.values()):
        assert time.monotonic() < deadline, "conversion did not finish"
        time.sleep(0.01)
    octoprint.get_slicer_upload_service().join_pending(timeout)


def _upload(client, name="benchy.gcode", settle=True, **form):
    response = client.post(
        "/api/files/local",
        files={"file": (name, b"G28\nG1 X10\n", "application/octet-stream")},
        data=form,
        headers={"X-Api-Key": "anything"},
    )
    if settle:
        _settle()
    return response


def test_version_passes_the_slicers_octoprint_check(client):
    body = client.get("/api/version", headers={"X-Api-Key": "anything"}).json()
    assert body["text"].startswith("OctoPrint")  # PrusaSlicer / Orca reject anything else
    assert body["api"] == "0.1"


@pytest.mark.parametrize("path", ["/api/server", "/api/settings", "/api/printerprofiles",
                                  "/api/printer", "/api/job", "/api/connection"])
def test_the_status_routes_answer(client, path):
    assert client.get(path).status_code == 200
    assert client.post("/api/login").json()["active"] is True


def test_upload_stores_the_file_in_nc_files(client, programs, service):
    response = _upload(client)
    assert response.status_code == 201  # OctoPrint's answer, Cura checks it
    local = response.json()["files"]["local"]
    # A slicer's .gcode is stored converted, as .ngc (core.gcode_converter).
    assert local["name"] == "benchy.ngc" and local["origin"] == "local"
    stored = (programs.root / "benchy.ngc").read_text().splitlines()
    # Its G28 runs before the program (header line), not inside it.
    assert stored[0] == "; LINUXCNC_UI_PRESTART: home"
    assert stored[1].startswith("; G28") and stored[2] == "G1 X10" and stored[-1].startswith("M2")
    assert not (programs.root / "benchy.gcode").exists()
    assert service.loaded == []  # no select / print: nothing loaded


def test_upload_into_a_folder_overwrites(client, programs):
    _upload(client, path="orca/")
    response = _upload(client, path="orca/")
    assert response.status_code == 201
    assert response.json()["files"]["local"]["path"] == "orca/benchy.ngc"
    assert (programs.root / "orca" / "benchy.ngc").is_file()


@pytest.mark.parametrize("flag", ["select", "print"])
def test_select_and_print_only_load_the_file(client, service, flag):
    service.running = True
    body = _upload(client, **{flag: "true"}).json()
    assert service.loaded == ["benchy.ngc"]
    assert body["effectiveSelect"] is True
    assert body["effectivePrint"] is False  # starting is off by default
    assert service.started == []


def test_print_starts_the_file_when_allowed(client, service):
    service.running = True
    service.allow_start = True
    body = _upload(client, print="true").json()
    assert service.loaded == ["benchy.ngc"]
    assert service.started == [slicer_module.RUN_ROUTE]  # the Start button's route
    assert body["effectiveSelect"] is True and body["effectivePrint"] is True


def test_select_never_starts_even_when_allowed(client, service):
    service.running = True
    service.allow_start = True
    body = _upload(client, select="true").json()
    assert body["effectiveSelect"] is True and body["effectivePrint"] is False
    assert service.started == []


def test_a_refused_start_still_reports_the_load(client, service):
    service.running = True
    service.allow_start = True
    service.run_ok = False  # e.g. not homed, machine off, a program running
    # an .ngc needs no conversion: load and start happen in the request
    body = _upload(client, name="benchy.ngc", print="true").json()
    assert body["effectiveSelect"] is True and body["effectivePrint"] is False


@pytest.fixture()
def slow_conversion(monkeypatch):
    """The background conversion waits until the test lets it go (or fails)."""
    gate = threading.Event()
    outcome = {"fail": False}
    original = ProgramFileService._convert_and_store

    def convert(self, filename, data, macro_names, **kwargs):
        assert gate.wait(10)
        if outcome["fail"]:
            raise ValueError("bad G-code")
        return original(self, filename, data, macro_names, **kwargs)

    monkeypatch.setattr(ProgramFileService, "_convert_and_store", convert)
    return gate, outcome


def test_a_long_conversion_answers_at_once_and_starts_afterwards(client, service, programs, slow_conversion):
    """The upload answers before the file is converted (nginx gives up after
    60 s); the start the slicer asked for follows the conversion."""
    gate, _ = slow_conversion
    service.running = service.allow_start = True
    response = _upload(client, print="true", settle=False)
    assert response.status_code == 201
    assert response.json()["files"]["local"]["path"] == "benchy.ngc"
    assert response.json()["effectivePrint"] is True  # what will be tried
    assert not (programs.root / "benchy.ngc").exists() and service.loaded == []
    # a second upload of the same file while it converts is refused
    assert _upload(client, settle=False).status_code == 409
    gate.set()
    _settle()
    assert (programs.root / "benchy.ngc").is_file()
    assert service.loaded == ["benchy.ngc"] and service.started == [slicer_module.RUN_ROUTE]


def test_a_failed_conversion_is_never_loaded(client, service, programs, slow_conversion):
    gate, outcome = slow_conversion
    service.running = True
    outcome["fail"] = True
    assert _upload(client, select="true", settle=False).status_code == 201
    gate.set()
    service.join_pending(10)
    assert service.loaded == [] and not (programs.root / "benchy.ngc").exists()


def test_no_start_while_linuxcnc_is_off(client, service):
    service.allow_start = True
    body = _upload(client, print="true").json()
    assert body["effectiveSelect"] is False and body["effectivePrint"] is False
    assert service.started == []


def test_start_allowed_reads_the_ui_setting(programs, monkeypatch):
    import services.UiSettingsService as settings_module

    class Settings:
        def __init__(self, value):
            self.value = value

        def read(self, key):
            assert key == "slicer.allow_start"
            if self.value is None:
                raise LookupError("not set")
            return self.value

    for value, expected in ((True, True), (False, False), ("yes", False), (None, False)):
        monkeypatch.setattr(settings_module, "get_ui_settings_service", lambda v=value: Settings(v))
        assert SlicerUploadService(programs).start_allowed() is expected


def test_upload_while_linuxcnc_is_off_is_stored_but_not_loaded(client, service, programs):
    body = _upload(client, print="true").json()
    assert body["effectiveSelect"] is False
    assert (programs.root / "benchy.ngc").is_file()


def test_only_gcode_is_accepted(client, programs):
    assert _upload(client, name="model.3mf").status_code == 415
    assert _upload(client, name="../escape.gcode").status_code in (201, 400)
    assert not (programs.root.parent / "escape.gcode").exists()


def test_a_folder_outside_nc_files_is_rejected(client):
    assert _upload(client, path="../outside").status_code == 400


def test_printer_state_follows_linuxcnc(client, service):
    assert client.get("/api/printer").json()["state"]["flags"]["operational"] is False
    service.running = True
    state = client.get("/api/printer").json()["state"]
    assert state["text"] == "Operational" and state["flags"]["ready"] is True


def test_load_is_skipped_while_linuxcnc_is_off(programs, monkeypatch):
    monkeypatch.setattr(slicer_module, "linuxcnc_pids", lambda: [])
    called = []
    monkeypatch.setattr(slicer_module.urllib.request, "urlopen", lambda *a, **k: called.append(a))
    assert SlicerUploadService(programs).load("x.gcode") is False
    assert called == []


def test_power_cycle_starts_through_run_powered_with_the_slicers_key(client, service):
    service.running = service.allow_start = service.cycle = True
    response = client.post(
        "/api/files/local",
        files={"file": ("benchy.gcode", b"G1 X1\n")},
        data={"print": "true"},
        headers={"X-Api-Key": "slicer-key"},
    )
    assert response.json()["effectivePrint"] is True
    _settle()  # the start follows the background conversion
    assert service.started == ["/api/v1/modules/program/run_powered"]
    assert service.tokens == ["slicer-key", "slicer-key"]
