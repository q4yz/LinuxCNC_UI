"""Moonraker subset for slicers: which filament is in which AMS slot.

    GET /server/info
    GET /server/database/item?namespace=lane_data

OrcaSlicer's *Moonraker* printer agent reads these two for its filament
sync. Uploads stay on the OctoPrint API (``routers/octoprint.py``). Lives in
the always-up system service, so a sync also works while the machine is off.
"""
from __future__ import annotations

import socket

from core.auth import presented_token
from fastapi import APIRouter, HTTPException, Query, Request
from models.MoonrakerModels import (
    MoonLaneData,
    MoonLaneDataResponse,
    MoonServerInfo,
    MoonServerInfoResponse,
)
from services.SlicerFilamentService import get_slicer_filament_service

LANE_NAMESPACE = "lane_data"

router = APIRouter(prefix="/server", tags=["Moonraker (slicer filament sync)"])


@router.get("/info", response_model=MoonServerInfoResponse, operation_id="moonrakerServerInfo",
            summary="Moonraker server info (slicer connection check)")
# @intent:INT-0109 The AMS slots' materials reach slicers through Moonraker's lane_data
def server_info() -> MoonServerInfoResponse:
    running = get_slicer_filament_service().machine_running()
    return MoonServerInfoResponse(result=MoonServerInfo(
        klippy_connected=running,
        klippy_state="ready" if running else "disconnected",
        hostname=socket.gethostname(),
    ))


@router.get("/database/item", response_model=MoonLaneDataResponse, operation_id="moonrakerLaneData",
            summary="The filament in each AMS slot (namespace lane_data only)",
            responses={404: {"description": "Another namespace, or no AMS slot is known."}})
# @intent:INT-0109 The AMS slots' materials reach slicers through Moonraker's lane_data
def database_item(request: Request, namespace: str = Query(...)) -> MoonLaneDataResponse:
    lanes = {}
    if namespace == LANE_NAMESPACE:
        lanes = get_slicer_filament_service().lanes(presented_token(request))
    if not lanes:
        raise HTTPException(status_code=404, detail=f"Namespace '{namespace}' not found")
    return MoonLaneDataResponse(result=MoonLaneData(namespace=namespace, value=lanes))


__all__ = ["router"]
