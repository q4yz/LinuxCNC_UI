"""``/api/v1/print-tuning`` — set the live Z offset, flow, pressure advance
and excluded objects of the loaded print (``PrintTuningService``). The
state itself is part of the base-thread snapshot (``print_tuning``); each
action answers with it too."""
from __future__ import annotations

from fastapi import APIRouter

from mappers.print_tuning.PrintTuningMapper import PrintTuningMapper
from models.PrintTuningModels import ObjectExclusion, PrintTuningState, PrintTuningUpdate
from services.program.PrintTuningService import get_print_tuning_service, loaded_program_line

router = APIRouter(prefix="/api/v1/print-tuning", tags=["print-tuning"])


# @intent:INT-0047 Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table
def _state() -> PrintTuningState:
    path, line = loaded_program_line()
    return PrintTuningMapper.to_response(get_print_tuning_service().state(path, line))


@router.put("", response_model=PrintTuningState, operation_id="setPrintTuning",
            summary="Set / adjust the live Z offset, set the flow",
            responses={400: {"description": "Out of range."}})
# @intent:INT-0047 Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table
def set_tuning(payload: PrintTuningUpdate) -> PrintTuningState:
    service = get_print_tuning_service()
    if payload.z_offset is not None:
        service.set_z_offset(payload.z_offset)
    if payload.z_adjust is not None:
        service.adjust_z_offset(payload.z_adjust)
    if payload.flow is not None:
        service.set_flow(payload.flow)
    if payload.pressure_advance is not None:
        service.set_pressure_advance(payload.pressure_advance)
    return _state()


@router.put("/objects/{index}", response_model=PrintTuningState, operation_id="setObjectExcluded",
            summary="Exclude an object of the loaded print (or include it again)",
            responses={400: {"description": "No such object."}})
# @intent:INT-0047 Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table
def set_object(index: int, payload: ObjectExclusion) -> PrintTuningState:
    path, _ = loaded_program_line()
    get_print_tuning_service().set_excluded(index, payload.excluded, path)
    return _state()
