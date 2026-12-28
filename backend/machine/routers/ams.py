"""``/api/v1/ams`` — the AMS filament unit (``services.filament.AmsService``)."""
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
# @intent:INT-0204 /api/v1/ams — the AMS filament unit (services.filament.AmsService)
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
# @intent:INT-0204 /api/v1/ams — the AMS filament unit (services.filament.AmsService)
async def feed(payload: AmsMoveRequest, index: int = _INDEX) -> AmsStateResponse:
    service = get_ams_service()
    await service.feed(index, payload.length, payload.speed)
    return service.state()


@router.post("/slots/{index}/unwind", response_model=AmsStateResponse, operation_id="amsUnwind",
             summary="Pull filament of a slot back (setup)")
# @intent:INT-0204 /api/v1/ams — the AMS filament unit (services.filament.AmsService)
async def unwind(payload: AmsMoveRequest, index: int = _INDEX) -> AmsStateResponse:
    service = get_ams_service()
    await service.unwind(index, payload.length, payload.speed)
    return service.state()


@router.put("/current", response_model=AmsStateResponse, operation_id="amsSetCurrentSlot",
            summary="Say which slot is really loaded (after loading / unloading by hand)")
# @intent:INT-0204 /api/v1/ams — the AMS filament unit (services.filament.AmsService)
def set_current(payload: AmsCurrentRequest) -> AmsStateResponse:
    service = get_ams_service()
    service.set_current(payload.slot)
    return service.state()


@router.put("/slots/{index}/material", response_model=AmsStateResponse, operation_id="amsSetMaterial",
            summary="Say what is in a slot (type, colour, temperatures) — the slicer syncs it")
# @intent:INT-0204 /api/v1/ams — the AMS filament unit (services.filament.AmsService)
def set_material(payload: AmsMaterial, index: int = _INDEX) -> AmsStateResponse:
    service = get_ams_service()
    service.set_material(index, payload)
    return service.state()


@router.delete("/slots/{index}/material", response_model=AmsStateResponse, operation_id="amsClearMaterial",
               summary="Forget what is in a slot")
# @intent:INT-0204 /api/v1/ams — the AMS filament unit (services.filament.AmsService)
def clear_material(index: int = _INDEX) -> AmsStateResponse:
    service = get_ams_service()
    service.set_material(index, None)
    return service.state()
