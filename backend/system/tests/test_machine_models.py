"""``/api/v1/system/machine-models``: the 3D models of the machine's parts."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import domain_file_services.service_factory as factory
from domain_file_services import MachineModelFileService, paths
from routers import machine_models
from services.UiSettingsService import is_machine_key

URL = "/api/v1/system/machine-models"
STL = b"solid bed\nendsolid bed\n"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "MACHINE_MODELS_DIR", tmp_path / "models")
    monkeypatch.setattr(factory, "_SERVICE_CACHE", {})
    app = FastAPI()
    app.include_router(machine_models.router)
    return TestClient(app)


def _upload(client, name="Bed plate.STL", data=STL):
    return client.post(URL, files={"file": (name, data)})


def test_a_model_is_stored_read_and_deleted(client, tmp_path):
    first, second = _upload(client).json()["file"], _upload(client).json()["file"]
    assert first != second and first.endswith(".stl")  # never overwrites: browsers keep a model for ever
    answer = client.get(f"{URL}/{first}")
    assert answer.content == STL and "immutable" in answer.headers["cache-control"]
    assert client.delete(f"{URL}/{first}").status_code == 204
    assert client.get(f"{URL}/{first}").status_code == 404
    assert client.delete(f"{URL}/{first}").status_code == 404
    assert [p.name for p in (tmp_path / "models").iterdir()] == [second]


@pytest.mark.parametrize("name, data", [("bed.step", STL), ("bed", STL), ("bed.stl", b"")])
def test_other_formats_and_empty_files_are_refused(client, name, data):
    assert _upload(client, name, data).status_code == 400


def test_a_model_that_is_too_large_leaves_nothing_behind(client, tmp_path, monkeypatch):
    monkeypatch.setattr(MachineModelFileService, "MAX_BYTES", 10)
    answer = _upload(client)
    assert answer.status_code == 400 and "larger" in answer.json()["detail"]
    assert list((tmp_path / "models").iterdir()) == []


@pytest.mark.parametrize("name", ["..%2Fsettings.stl", "%2Fetc%2Fpasswd", "..%5Cx.stl", "x.stl.part"])
def test_only_stored_models_are_served(client, tmp_path, name):
    (tmp_path / "settings.stl").write_bytes(b"secret")
    assert client.get(f"{URL}/{name}").status_code == 404
    assert client.delete(f"{URL}/{name}").status_code == 404
    assert (tmp_path / "settings.stl").exists()


def test_the_parts_describe_the_machine_so_only_an_admin_sets_them():
    assert is_machine_key("viewer.machine_parts")
