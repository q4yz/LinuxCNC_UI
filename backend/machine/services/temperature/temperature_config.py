"""Shared helper for reading the active ``hardware.json`` payload."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import List, Dict, Any

from services.machine.HardwareConfigService import HardwareConfigService

logger = logging.getLogger("backend.temperature_service")

# @intent:INT-0261 Shared helper for reading the active hardware.json payload
def get_temperature_sensors(active_path: Path | None = None) -> List[Dict[str, Any]]:
    config_service = HardwareConfigService(active_path)
    raw_sensors = config_service.get_temperature_sensors()

    out: List[Dict[str, Any]] = []
    for entry in raw_sensors:
        if not isinstance(entry, dict):
            continue
        if not isinstance(entry.get("id"), str) or not entry["id"]:
            continue
        out.append(entry)
    return out


__all__ = ["get_temperature_sensors"]