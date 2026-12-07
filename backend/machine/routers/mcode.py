"""``/api/v1/mcode`` — execute LinuxCNC user M-codes (M104–M190, M180–M186)."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from services.machine.McodeService import get_mcode_service

router = APIRouter(prefix="/api/v1/mcode", tags=["mcode"])


class McodeRequest(BaseModel):
    """Parameters forwarded by a LinuxCNC user M-code program."""

    code: str = Field(..., min_length=1, max_length=16, description="M-code name (e.g. M104, M106, M180).")
    p: float = Field(0.0, description="P word value (-1 when omitted by LinuxCNC).")
    q: float = Field(0.0, description="Q word value (-1 when omitted by LinuxCNC).")
    p_given: Optional[bool] = Field(
        None,
        description="Whether the caller explicitly supplied a P argument.",
    )


class McodeResponse(BaseModel):
    status: str = "ok"
    code: str
    action: str


@router.post(
    "",
    response_model=McodeResponse,
    operation_id="executeMcode",
    summary="Execute a user M-code (heaters, fans, LEDs, print tuning)",
    responses={400: {"description": "Invalid M-code, missing argument, unknown device, or heating timeout."}},
)
# @intent:INT-0047 Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table
async def execute_mcode(payload: McodeRequest, request: Request) -> McodeResponse:
    result = await get_mcode_service().execute(
        payload.code,
        payload.p,
        payload.q,
        p_given=payload.p_given,
        is_disconnected=request.is_disconnected,
    )
    return McodeResponse(**result)


__all__ = ["McodeRequest", "McodeResponse", "router"]
