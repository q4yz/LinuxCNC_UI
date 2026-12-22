"""The AMS slots as a slicer's filament sync reads them (``routers/moonraker.py``).

What is in a slot is the operator's entry on the AMS card
(``core.filament_materials``). While LinuxCNC runs, the machine backend
adds what only it knows: how many slots there are, and which are empty.
"""
from __future__ import annotations

import json
import logging
import urllib.request
from collections.abc import Callable
from typing import Any

from core.filament_materials import load_materials
from models.AmsModels import AmsMaterial
from models.MoonrakerModels import MoonLane
from services.MachineLifecycleService import linuxcnc_pids
from services.SlicerUploadService import MACHINE_BACKEND

logger = logging.getLogger("backend.system.slicer_filament")

SNAPSHOT_ROUTE = "/api/v1/base-thread/snapshot"
#: The slicer gives up after 10 s.
SNAPSHOT_TIMEOUT_S = 3


class SlicerFilamentService:
    def __init__(
        self,
        materials: Callable[[], dict[int, AmsMaterial]] = load_materials,
        machine_backend: str = MACHINE_BACKEND,
    ) -> None:
        self._materials = materials
        self._machine_backend = machine_backend

    # @intent:INT-0109 The AMS slots' materials reach slicers through Moonraker's lane_data
    def machine_running(self) -> bool:
        return bool(linuxcnc_pids())

    # @intent:INT-0109 The AMS slots' materials reach slicers through Moonraker's lane_data
    def lanes(self, token: str = "") -> dict[str, MoonLane]:
        """``lane1`` ... — one per slot, in the slicer's tool order."""
        materials = self._materials()
        count = max(materials, default=-1) + 1
        empty: set[int] = set()
        snapshot = self._snapshot(token) if self.machine_running() else None
        if snapshot is not None:
            ams = snapshot.get("ams")
            if not ams:  # the running machine has no AMS
                return {}
            count = int(ams.get("slot_count") or count)
            if ams.get("connected"):  # without the board every sensor reads empty
                empty = {slot["index"] for slot in ams.get("slots", []) if slot.get("status") == "empty"}
        out: dict[str, MoonLane] = {}
        for index in range(count):
            material = None if index in empty else materials.get(index)
            lane = MoonLane(lane=str(index))
            if material is not None:
                lane = MoonLane(lane=str(index), **material.model_dump())
            out[f"lane{index + 1}"] = lane
        return out

    # @intent:INT-0109 The AMS slots' materials reach slicers through Moonraker's lane_data
    def _snapshot(self, token: str) -> dict[str, Any] | None:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        request = urllib.request.Request(self._machine_backend + SNAPSHOT_ROUTE, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=SNAPSHOT_TIMEOUT_S) as response:
                data = json.load(response)
        except (OSError, ValueError) as exc:
            logger.warning("AMS state not read from the machine backend: %s", exc)
            return None
        return data if isinstance(data, dict) else None


# @intent:INT-0109 The AMS slots' materials reach slicers through Moonraker's lane_data
def get_slicer_filament_service() -> SlicerFilamentService:
    return SlicerFilamentService()


__all__ = ["SlicerFilamentService", "get_slicer_filament_service"]
