"""HTTP router for the axis module."""
from __future__ import annotations

from fastapi import APIRouter

from models.AxisModels import (
    AxisSettingsCommand,
    HomeAxisCommand,
    AxisStatusResponse,
)

from services.motion.AxisService import get_axis_service


router = APIRouter(
    prefix="/api/v1/modules/axis",
    tags=["modules:axis"],
)


@router.post(
    "/home",
    summary="Home Axis",
    description="Home a specific axis by letter ('x' / 'y' / 'z'), or every axis when axis='all'.",
    operation_id="homeAxis",
    response_model=AxisStatusResponse,
)
# @intent:INT-0205 HTTP router for the axis module
def _home_axis_endpoint(cmd: HomeAxisCommand) -> AxisStatusResponse:
    """Dispatch a home command via the facade.

    The endpoint always switches to ``MODE_MANUAL`` first so a stale
    ``MODE_AUTO`` does not silently swallow the home command. This
    happens inside :meth:`AxisService.home_single_axes`; the
    router only translates the HTTP edge.
    """
    get_axis_service().home_single_axes(cmd.axis)
    return AxisStatusResponse(status="success")


@router.post(
    "/settings",
    summary="Axis Settings",
    description="Update axis settings including speed multiplier and absolute limit.",
    operation_id="axisSettings",
    response_model=AxisStatusResponse,
)
# @intent:INT-0205 HTTP router for the axis module
def _axis_settings_endpoint(cmd: AxisSettingsCommand) -> AxisStatusResponse:
    """Apply axis speed settings to the running LinuxCNC session."""
    get_axis_service().update_settings(cmd.multiplier, cmd.absolute_speed_limit)
    return AxisStatusResponse(status="success")


__all__ = ["router"]
