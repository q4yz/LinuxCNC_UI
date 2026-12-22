"""Responses of the Moonraker subset slicers read the loaded filament from
(``/server/info``, ``/server/database/item?namespace=lane_data``).

Field names and types follow Moonraker's API and the ``lane_data``
namespace OrcaSlicer parses, not this project's style.
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class MoonServerInfo(BaseModel):
    klippy_connected: bool
    klippy_state: str = Field(..., description="'ready' while LinuxCNC runs, else 'disconnected'.")
    hostname: str
    moonraker_version: str = "v0.9.3-linuxcnc-ui"
    api_version: list[int] = Field(default_factory=lambda: [1, 5, 0])
    api_version_string: str = "1.5.0"


class MoonServerInfoResponse(BaseModel):
    result: MoonServerInfo


class MoonLane(BaseModel):
    lane: str = Field(..., description="The tool number T<n>, 0-based, as text (slicers skip a number).")
    material: str = Field("", description="Empty: no filament in the lane.")
    color: str = Field("", description="'#RRGGBB'.")
    nozzle_temp: int = Field(0, description="°C; 0: the slicer's own.")
    bed_temp: int = Field(0, description="°C; 0: the slicer's own.")
    name: str = ""


class MoonLaneData(BaseModel):
    namespace: str
    key: str | None = None
    value: dict[str, MoonLane]


class MoonLaneDataResponse(BaseModel):
    result: MoonLaneData


__all__ = ["MoonLane", "MoonLaneData", "MoonLaneDataResponse", "MoonServerInfo", "MoonServerInfoResponse"]
