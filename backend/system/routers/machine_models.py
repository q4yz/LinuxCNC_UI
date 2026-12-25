"""``/api/v1/system/machine-models`` — the 3D models of the machine's parts.

Files only: which part a model is, where it sits and which axes move it is
the UI setting ``viewer.machine_parts`` (the frontend owns its shape). See
``domain_file_services.MachineModelFileService``.
"""
from __future__ import annotations

from fastapi import APIRouter, File, Path, Response, UploadFile
from fastapi.responses import FileResponse

from exceptions import BadRequestError, NotFoundError
from models.MachineModelModels import MachineModelResponse
from services import get_machine_model_service

router = APIRouter(prefix="/api/v1/system/machine-models", tags=["machine-models"])

_FILE = Path(..., description="Name the model is stored under.")


@router.post("", response_model=MachineModelResponse, operation_id="uploadMachineModel",
             summary="Upload a machine part's 3D model",
             description="STL, OBJ or 3MF, at most 50 MB. Always stored as a new file.",
             responses={400: {"description": "Another format, empty or too large."}})
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def upload_model(file: UploadFile = File(...)) -> MachineModelResponse:
    try:
        return MachineModelResponse(file=get_machine_model_service().save_model(file.filename or "", file.file))
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    finally:
        file.file.close()


@router.get("/{file}", response_class=FileResponse, operation_id="readMachineModel",
            summary="Download a machine part's 3D model", responses={404: {"description": "No such model."}})
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def read_model(file: str = _FILE) -> FileResponse:
    try:
        path = get_machine_model_service().model_path(file)
    except (ValueError, FileNotFoundError) as exc:
        raise NotFoundError(f"No machine model {file!r}") from exc
    # a stored model never changes: browsers need not ask again
    return FileResponse(path, media_type="application/octet-stream",
                        headers={"Cache-Control": "private, max-age=31536000, immutable"})


@router.delete("/{file}", status_code=204, operation_id="deleteMachineModel",
               summary="Delete a machine part's 3D model", responses={404: {"description": "No such model."}})
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def delete_model(file: str = _FILE) -> Response:
    try:
        get_machine_model_service().model_path(file).unlink()
    except (ValueError, FileNotFoundError) as exc:
        raise NotFoundError(f"No machine model {file!r}") from exc
    return Response(status_code=204)


__all__ = ["router"]
