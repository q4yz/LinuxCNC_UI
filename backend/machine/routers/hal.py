"""HTTP router for the machine's HAL pins (the Debug page's pin tree).

``/layout``: every IN and OUT pin, from live ``halcmd`` introspection (or
its mock fallback) via :class:`HalPinSignalService`, cached;
``/pins``: every pin with its value, fresh; the pin values router reads
the ones on screen. (The Visual HAL editor and its ``.hal`` file
reading / saving were removed.)

This stays a machine-backend-only concern: the system backend never
imports anything from this module.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from fastapi import APIRouter

from models.HalModels import HalLayoutResponse, HalPinStatesResponse
from services.hal.HalPinSignalService import get_hal_pin_signal_service

logger = logging.getLogger("backend.routers.hal")

router = APIRouter(prefix="/api/v1/hal", tags=["hal"])


@router.get(
    "/layout",
    response_model=HalLayoutResponse,
    summary="Get every HAL pin",
    description="Every available IN pin and OUT pin (live HAL introspection, cached); `signals` is empty.",
)
# @intent:INT-0047 Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table
def get_layout() -> HalLayoutResponse:
    base = get_hal_pin_signal_service().get_layout()
    return HalLayoutResponse(in_pins=base.in_pins, out_pins=base.out_pins, signals=[])


@router.get(
    "/pins",
    response_model=HalPinStatesResponse,
    summary="Read every HAL pin with its current value",
    description=(
        "A fresh read of all pins and their values (one `halcmd show pin`), "
        "for the debug view. Not cached and not live — call again to refresh."
    ),
    operation_id="getHalPinStates",
)
# @intent:INT-0047 Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table
def get_pin_states() -> HalPinStatesResponse:
    read_at = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    return HalPinStatesResponse(pins=get_hal_pin_signal_service().read_pin_states(), read_at=read_at)


__all__ = ["router"]
