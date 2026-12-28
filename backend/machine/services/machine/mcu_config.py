"""Shared helper for reading the active ``hardware.json``'s ``mcus[]``."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from services.machine.HardwareConfigService import HardwareConfigService


# @intent:INT-0243 Shared helper for reading the active hardware.json's mcus[]
def get_mcus(active_path: Path | None = None) -> List[Dict[str, Any]]:
    config_service = HardwareConfigService(active_path)

    out: List[Dict[str, Any]] = []
    for entry in config_service.get_mcus():
        if not isinstance(entry, dict):
            continue
        if not isinstance(entry.get("id"), str) or not entry["id"]:
            continue
        out.append(entry)
    return out


__all__ = ["get_mcus"]
