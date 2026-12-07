"""``/api/v1/timelapse`` — the prints' timelapses: list, frames, video, save,
delete (``TimelapseService``). Recording is the UI setting
``timelapse.enabled`` (on by default)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from models.PrintStatsModels import Timelapse, TimelapseList
from services.camera.TimelapseService import TimelapseService, get_timelapse_service

router = APIRouter(prefix="/api/v1/timelapse", tags=["timelapse"])


@router.get("", response_model=TimelapseList, operation_id="listTimelapses",
            summary="The recorded timelapses, newest first")
# @intent:INT-0047 Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table
def list_timelapses() -> TimelapseList:
    service = get_timelapse_service()
    return TimelapseList(
        enabled=bool(TimelapseService._setting_enabled()),
        ffmpeg=service.ffmpeg_available(),
        recent_limit=service.RECENT,
        timelapses=[Timelapse.model_validate(meta) for meta in service.list()],
    )


@router.get("/{timelapse_id}/frames/{index}", operation_id="getTimelapseFrame",
            summary="One frame (JPEG, 1-based)", response_class=FileResponse,
            responses={200: {"content": {"image/jpeg": {}}}, 404: {"description": "No such frame."}})
# @intent:INT-0047 Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table
def get_frame(timelapse_id: str, index: int) -> FileResponse:
    path = get_timelapse_service().frame(timelapse_id, index)
    if path is None:
        raise HTTPException(status_code=404, detail="No such frame.")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})


@router.get("/{timelapse_id}/video", operation_id="getTimelapseVideo", summary="The rendered video (MP4)",
            response_class=FileResponse,
            responses={200: {"content": {"video/mp4": {}}}, 404: {"description": "No video (yet)."}})
# @intent:INT-0047 Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table
def get_video(timelapse_id: str) -> FileResponse:
    path = get_timelapse_service().video(timelapse_id)
    if path is None:
        raise HTTPException(status_code=404, detail="No video for this timelapse.")
    return FileResponse(path, media_type="video/mp4", filename=f"{timelapse_id}.mp4")


@router.post("/{timelapse_id}/save", status_code=204, operation_id="saveTimelapse",
             summary="Keep a timelapse (a new print no longer drops it)",
             responses={404: {"description": "No such timelapse."}})
# @intent:INT-0047 Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table
def save_timelapse(timelapse_id: str) -> None:
    if not get_timelapse_service().save(timelapse_id):
        raise HTTPException(status_code=404, detail="No such timelapse.")


@router.delete("/{timelapse_id}", status_code=204, operation_id="deleteTimelapse", summary="Delete a timelapse",
               responses={404: {"description": "No such timelapse (or it is still recording)."}})
# @intent:INT-0047 Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table
def delete_timelapse(timelapse_id: str) -> None:
    if not get_timelapse_service().delete(timelapse_id):
        raise HTTPException(status_code=404, detail="No such timelapse, or it is still recording.")
