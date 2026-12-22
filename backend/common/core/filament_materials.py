"""What is in each AMS slot: ``data/ams_materials.json``.

The operator sets it on the AMS card (machine backend); the system
service reads it for the slicer's filament sync, so the slicer also gets
it while the machine is off.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from core.atomic_json import atomic_write_json
from core.secret_file import DATA_DIR
from models.AmsModels import AmsMaterial
from pydantic import ValidationError

logger = logging.getLogger("backend.filament.materials")

FILE_ENV = "LINUXCNC_UI_AMS_MATERIALS"


# @intent:INT-0109 The AMS slots' materials reach slicers through Moonraker's lane_data
def materials_file() -> Path:
    return Path(os.environ.get(FILE_ENV) or DATA_DIR / "ams_materials.json")


# @intent:INT-0109 The AMS slots' materials reach slicers through Moonraker's lane_data
def load_materials(path: Path | None = None) -> dict[int, AmsMaterial]:
    """Slot index -> material; slots nobody described are left out."""
    path = path or materials_file()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        slots = raw["slots"].items()
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        logger.warning("%s is unreadable (%s): no AMS materials", path, exc)
        return {}
    out: dict[int, AmsMaterial] = {}
    for index, value in slots:
        try:
            out[int(index)] = AmsMaterial.model_validate(value)
        except (ValueError, ValidationError) as exc:
            logger.warning("%s: slot %s ignored: %s", path, index, exc)
    return out


# @intent:INT-0109 The AMS slots' materials reach slicers through Moonraker's lane_data
def save_material(index: int, material: AmsMaterial | None, path: Path | None = None) -> dict[int, AmsMaterial]:
    """Store one slot's material (``None``: forget it) and return all."""
    path = path or materials_file()
    materials = load_materials(path)
    if material is None:
        materials.pop(index, None)
    else:
        materials[index] = material
    atomic_write_json(path, {"slots": {str(i): m.model_dump() for i, m in materials.items()}})
    return materials


__all__ = ["load_materials", "materials_file", "save_material"]
