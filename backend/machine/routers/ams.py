"""``/api/v1/ams`` — the AMS filament unit (``services.filament.AmsService``).

A tool change goes through MDI (``M640 P<slot>``) so the motion half —
park, cut, purge — runs too; the other commands talk to the unit only.
The unit's state is part of the base-thread snapshot (``ams``); each
command answers with it too."""
from __future__ import annotations

from core import filament_contract
from exceptions import ConflictError
from fastapi import APIRouter, Path
from models.AmsModels import (
    AmsChangeRequest,
    AmsCurrentRequest,
    AmsMaterial,
    AmsMoveRequest,
    AmsStateResponse,
)
from services.filament.AmsService import get_ams_service

router = APIRouter(prefix="/api/v1/ams", tags=["ams"])

_INDEX = Path(..., ge=0, le=3, description="The slot, 0-3.")


@router.post("/change", response_model=AmsStateResponse, operation_id="amsChangeTool",
             summary="Load a slot (or -1: unload) — runs M640 (park, cut, change, purge)",
             responses={409: {"description": "No [ams], or a change is running."}})
# @intent:INT-0047 Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table
def change(payload: AmsChangeRequest) -> AmsStateResponse:
    service = get_ams_service()
    if not service.configured:
        raise ConflictError("This machine has no [ams] in its profile.")
    if service.changing:
        raise ConflictError("A tool change is running.")
    from services.machine.StateService import get_state_service

    get_state_service().run_mdi(f"{filament_contract.M_CODE} P{payload.slot}")
    return service.state()


@router.post("/slots/{index}/feed", response_model=AmsStateResponse, operation_id="amsFeed",
             summary="Push filament of a slot towards the printer (setup)")
# @intent:INT-0047 Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table
async def feed(payload: AmsMoveRequest, index: int = _INDEX) -> AmsStateResponse:
    service = get_ams_service()
    await service.feed(index, payload.length, payload.speed)
    return service.state()


@router.post("/slots/{index}/unwind", response_model=AmsStateResponse, operation_id="amsUnwind",
             summary="Pull filament of a slot back (setup)")
# @intent:INT-0047 Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table
async def unwind(payload: AmsMoveRequest, index: int = _INDEX) -> AmsStateResponse:
    service = get_ams_service()
    await service.unwind(index, payload.length, payload.speed)
    return service.state()


@router.put("/current", response_model=AmsStateResponse, operation_id="amsSetCurrentSlot",
            summary="Say which slot is really loaded (after loading / unloading by hand)")
# @intent:INT-0047 Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table
def set_current(payload: AmsCurrentRequest) -> AmsStateResponse:
    service = get_ams_service()
    service.set_current(payload.slot)
    return service.state()


@router.put("/slots/{index}/material", response_model=AmsStateResponse, operation_id="amsSetMaterial",
            summary="Say what is in a slot (type, colour, temperatures) — the slicer syncs it")
# @intent:INT-0109 The AMS slots' materials reach slicers through Moonraker's lane_data
def set_material(payload: AmsMaterial, index: int = _INDEX) -> AmsStateResponse:
    service = get_ams_service()
    service.set_material(index, payload)
    return service.state()


@router.delete("/slots/{index}/material", response_model=AmsStateResponse, operation_id="amsClearMaterial",
               summary="Forget what is in a slot")
# @intent:INT-0109 The AMS slots' materials reach slicers through Moonraker's lane_data
def clear_material(index: int = _INDEX) -> AmsStateResponse:
    service = get_ams_service()
    service.set_material(index, None)
    return service.state()
