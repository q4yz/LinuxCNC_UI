"""The Moonraker subset OrcaSlicer reads the AMS filament from
(``MoonrakerPrinterAgent::fetch_moonraker_filament_data``)."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from models.AmsModels import AmsMaterial
from routers import moonraker
from services.SlicerFilamentService import SlicerFilamentService

URL = "/server/database/item?namespace=lane_data"


class _Fake(SlicerFilamentService):
    def __init__(self):
        super().__init__(materials=lambda: self.stored)
        self.stored = {
            0: AmsMaterial(material="PLA", color="#FF0000", nozzle_temp=210, bed_temp=60),
            2: AmsMaterial(material="PETG", color="#00FF00"),
        }
        self.running, self.snapshot, self.token = False, None, None

    def machine_running(self):
        return self.running

    def _snapshot(self, token):
        self.token = token
        return self.snapshot


@pytest.fixture()
def fake(monkeypatch):
    service = _Fake()
    monkeypatch.setattr(moonraker, "get_slicer_filament_service", lambda: service)
    return service


@pytest.fixture()
def client(fake):
    app = FastAPI()
    app.include_router(moonraker.router)
    return TestClient(app)


def _ams(**over):
    slots = [{"index": i, "status": "ready"} for i in range(4)]
    slots[2]["status"] = "empty"
    return {"ams": {"slot_count": 4, "connected": True, "slots": slots, **over}}


def _materials(client):
    value = client.get(URL).json()["result"]["value"]
    return [lane["material"] for lane in value.values()]


def test_the_stored_materials_with_the_machine_off(client):
    result = client.get(URL).json()["result"]
    assert result["namespace"] == "lane_data"
    lanes = result["value"]
    assert list(lanes) == ["lane1", "lane2", "lane3"]
    # "lane" is text (Orca skips a number), the temperatures are numbers
    assert lanes["lane1"] == {"lane": "0", "material": "PLA", "color": "#FF0000",
                              "nozzle_temp": 210, "bed_temp": 60, "name": ""}
    assert lanes["lane2"]["lane"] == "1" and lanes["lane2"]["material"] == ""


def test_a_running_machine_adds_the_slot_count_and_the_empty_slots(client, fake):
    fake.running, fake.snapshot = True, _ams()
    response = client.get(URL, headers={"X-Api-Key": "key"})
    assert [lane["material"] for lane in response.json()["result"]["value"].values()] == ["PLA", "", "", ""]
    assert fake.token == "key"


def test_sensors_do_not_count_while_the_board_is_offline(client, fake):
    fake.running, fake.snapshot = True, _ams(connected=False)
    assert _materials(client) == ["PLA", "", "PETG", ""]


def test_the_stored_materials_when_the_machine_backend_does_not_answer(client, fake):
    fake.running = True
    assert _materials(client) == ["PLA", "", "PETG"]


def test_not_found_without_an_ams_or_for_another_namespace(client, fake):
    assert client.get("/server/database/item?namespace=mainsail").status_code == 404
    fake.running, fake.snapshot = True, {"ams": None}
    assert client.get(URL).status_code == 404
    fake.running, fake.stored = False, {}
    assert client.get(URL).status_code == 404


def test_server_info(client, fake):
    info = client.get("/server/info").json()["result"]
    assert info["klippy_state"] == "disconnected" and info["moonraker_version"] and info["hostname"]
    fake.running = True
    assert client.get("/server/info").json()["result"]["klippy_state"] == "ready"
