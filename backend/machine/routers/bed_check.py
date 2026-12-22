"""``/api/v1/bed-check`` — the empty-bed check before Z homes
(``services.vision.BedCheckService``): its pictures of the empty bed, a
test, and "home anyway". On / off is the UI setting ``smart.bed_check``."""
from __future__ import annotations

from exceptions import NotFoundError
from fastapi import APIRouter, Path
from fastapi.responses import FileResponse
from models.BedCheckModels import BedCheckResult, BedCheckState, BedReferenceRequest
from services.vision.BedCheckService import get_bed_check_service

router = APIRouter(prefix="/api/v1/bed-check", tags=["bed check"])

_JPEG: dict[int | str, dict[str, object]] = {200: {"content": {"image/jpeg": {}}},
                                             404: {"description": "No such picture."}}


@router.get("", response_model=BedCheckState, operation_id="getBedCheck", summary="The check's setup and last result")
# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def get_state() -> BedCheckState:
    return get_bed_check_service().state()


@router.post("/home-xy", status_code=204, operation_id="bedCheckHomeXy",
             summary="Home X and Y only (the head as the check sees it); Z does not home")
# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def home_xy() -> None:
    from services.motion.HomingRoutineService import get_homing_routine_service

    get_homing_routine_service().start_xy()


@router.post("/picture", response_model=int, operation_id="bedCheckTakePicture",
             summary="Take a picture (to mark the empty bed in); its number")
# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def take_picture() -> int:
    return get_bed_check_service().take_picture()


@router.get("/picture", operation_id="bedCheckPicture", summary="The picture last taken", response_class=FileResponse,
            responses=_JPEG)
# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def get_picture() -> FileResponse:
    path = get_bed_check_service().picture_path()
    if not path.is_file():
        raise NotFoundError("The picture")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.post("/references", response_model=BedCheckState, operation_id="bedCheckAddReference",
             summary="Keep the picture last taken as the empty bed")
# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def add_reference(payload: BedReferenceRequest) -> BedCheckState:
    get_bed_check_service().add_reference(payload)
    return get_bed_check_service().state()


@router.get("/references/{reference_id}/picture", operation_id="bedCheckReferencePicture",
            summary="A picture of the empty bed", response_class=FileResponse, responses=_JPEG)
# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def get_reference_picture(reference_id: int = Path(..., ge=1)) -> FileResponse:
    path = get_bed_check_service().reference_path(reference_id)
    if not path.is_file():
        raise NotFoundError("The picture")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.delete("/references/{reference_id}", response_model=BedCheckState, operation_id="bedCheckDeleteReference",
               summary="Delete a picture of the empty bed")
# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def delete_reference(reference_id: int = Path(..., ge=1)) -> BedCheckState:
    get_bed_check_service().delete_reference(reference_id)
    return get_bed_check_service().state()


@router.post("/test", response_model=BedCheckResult, operation_id="bedCheckTest",
             summary="Look at the bed now (nothing moves)")
# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def test() -> BedCheckResult:
    return get_bed_check_service().check()


@router.post("/skip", status_code=204, operation_id="bedCheckSkipNext",
             summary="Home anyway: the next homing (within 10 minutes) runs without the check")
# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def skip() -> None:
    get_bed_check_service().skip_next()


@router.post("/dismiss", status_code=204, operation_id="bedCheckDismiss", summary="Close the notice; the check stays on")
# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def dismiss() -> None:
    get_bed_check_service().dismiss()


__all__ = ["router"]
