"""``/api/v1/spaghetti`` — spaghetti detection (``services.vision.SpaghettiService``):
its state, a test, and answering its notice. On / off is the UI setting
``smart.spaghetti``."""
from __future__ import annotations

from exceptions import NotFoundError
from fastapi import APIRouter, Query
from fastapi.responses import FileResponse
from models.SpaghettiModels import SpaghettiState, SpaghettiTest
from services.vision.SpaghettiService import get_spaghetti_service

router = APIRouter(prefix="/api/v1/spaghetti", tags=["spaghetti detection"])


@router.get("", response_model=SpaghettiState, operation_id="getSpaghetti", summary="What the detection does now")
# @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
def get_state() -> SpaghettiState:
    return get_spaghetti_service().state()


@router.get("/picture", operation_id="spaghettiPicture", summary="The picture of the last detection or test",
            response_class=FileResponse,
            responses={200: {"content": {"image/jpeg": {}}}, 404: {"description": "No such picture."}})
# @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
def get_picture() -> FileResponse:
    path = get_spaghetti_service().picture_path()
    if not path.is_file():
        raise NotFoundError("The picture")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.post("/test", response_model=SpaghettiTest, operation_id="spaghettiTest",
             summary="Look now (nothing is paused)")
# @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
async def test() -> SpaghettiTest:
    return await get_spaghetti_service().test()


@router.post("/dismiss", status_code=204, operation_id="spaghettiDismiss", summary="Close the notice")
# @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
async def dismiss(ignore_print: bool = Query(False, description="Do not look at this print any more.")) -> None:
    get_spaghetti_service().dismiss(ignore_print)


__all__ = ["router"]
