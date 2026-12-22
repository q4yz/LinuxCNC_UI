"""Mapper for the base-thread snapshot response.

Builds a :class:`models.BaseThreadStateResponse.BaseThreadSnapshotResponse`
from the already-populated sub-snapshot dicts produced by the
``_read_progress`` / ``_sensors_snapshot`` / ``_tools_snapshot`` /
``_axis_state`` helpers in :mod:`routers.base_thread`.

The router owns the decision of *which* sub-snapshots to compute
(controlled by ``?mode=``); this mapper only assembles the
:class:`BaseThreadSnapshotResponse` and stamps the snapshot's
``timestamp``.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List, Optional, Union

from models.BaseThreadStateResponse import BaseThreadSnapshotResponse
from models.AmsModels import AmsStateResponse
from models.AxisModels import AxisStateResponse, SpeedOverrideResponse
from models.IoModels import IoState
from models.LedModels import Led
from models.McuModels import McuStateResponse
from models.PrintTuningModels import PrintTuningState
from models.BedCheckModels import BedCheckHold
from models.SpaghettiModels import SpaghettiHold
from models.program.ProgramModels import ProgramProgressResponse
from models.TemperatureStateResponse import TemperatureStateResponse
from mappers.tools.ToolResponseMapper import ToolStateResponseModel
from models.tools.HeaterModels import HeaterStateResponse


# @intent:INT-0041 Mappers turn pins into state DTOs and DTOs into response models, one direction each
def _utc_timestamp() -> str:
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z")
    )


class BaseThreadSnapshotMapper:
    """Assembles the per-request base-thread snapshot payload."""

    # @intent:INT-0041 Mappers turn pins into state DTOs and DTOs into response models, one direction each
    @classmethod
    def to_response(
        cls,
        *,
        progress: Optional[ProgramProgressResponse] = None,
        sensors: Optional[Dict[str, Union[HeaterStateResponse, TemperatureStateResponse]]] = None,
        tools: Optional[Dict[str, ToolStateResponseModel]] = None,
        axis: Optional[Dict[str, AxisStateResponse]] = None,
        mcus: Optional[Dict[str, McuStateResponse]] = None,
        speed_override: Optional[SpeedOverrideResponse] = None,
        io: Optional[IoState] = None,
        leds: Optional[List[Led]] = None,
        print_tuning: Optional[PrintTuningState] = None,
        ams: Optional[AmsStateResponse] = None,
        bed_check: Optional[BedCheckHold] = None,
        spaghetti: Optional[SpaghettiHold] = None,
    ) -> BaseThreadSnapshotResponse:
        """Return a snapshot whose ``None`` sub-snapshots will be
        stripped by the route's ``response_model_exclude_none=True``.
        """
        return BaseThreadSnapshotResponse(
            progress=progress,
            sensors=sensors,
            tools=tools,
            axis=axis,
            mcus=mcus,
            speed_override=speed_override,
            io=io,
            leds=leds,
            print_tuning=print_tuning,
            ams=ams,
            bed_check=bed_check,
            spaghetti=spaghetti,
            timestamp=_utc_timestamp(),
        )
