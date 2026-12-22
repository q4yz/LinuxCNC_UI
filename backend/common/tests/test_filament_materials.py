"""``data/ams_materials.json``: written by the machine backend, read by both."""
from __future__ import annotations

import json

from core.filament_materials import load_materials, save_material
from models.AmsModels import AmsMaterial


def test_round_trip_and_clear(tmp_path):
    path = tmp_path / "m.json"
    assert load_materials(path) == {}
    pla = AmsMaterial(material="PLA", color="#112233", name="Brand")
    save_material(3, pla, path)
    save_material(0, pla, path)
    assert load_materials(path) == {0: pla, 3: pla}
    save_material(3, None, path)
    assert load_materials(path) == {0: pla}


def test_a_damaged_file_or_slot_does_not_break_the_rest(tmp_path):
    path = tmp_path / "m.json"
    for text in ("{", "[]", '{"slots": 3}', "{}"):
        path.write_text(text)
        assert load_materials(path) == {}
    path.write_text(json.dumps({"slots": {"x": {}, "0": {"material": ""}, "1": {"material": "ABS"}}}))
    assert list(load_materials(path)) == [1]
