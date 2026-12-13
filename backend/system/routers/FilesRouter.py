"""``/api/v1/programs`` HTTP surface.

Thin wrapper around :class:`ProgramFileService` for the file-CRUD
endpoints (``list``, ``upload``, ``delete``, ``content``). The
``load_program`` flow keeps its original shape because wrapping
the ``linuxcnc.execute_sync_cmd`` calls behind a
:class:`ProgramLoader` service is explicitly out of scope for
this pass â€” the body of the handler is marked with a ``TODO``
that points to the follow-up.

All filesystem calls are funneled through the service. The
``os``/``shutil`` imports are gone; the helper that used to
normalize ``\\`` and split on ``/`` now lives in
:meth:`ProgramFileService.safe_join` so the path-safety contract
stays single-sourced.

Endpoint naming follows the same pattern as the machineconfig
module:

    GET    /api/v1/programs                     — list files and folders (recursive)
    POST   /api/v1/programs/upload             — upload a file (optional ``directory``)
    POST   /api/v1/programs/folder             — create a folder
    PUT    /api/v1/programs/rename             — move / rename a file or folder
    POST   /api/v1/programs/copy               — copy a file or folder
    DELETE /api/v1/programs/{path}             — delete (``recursive`` for a folder with content)
    GET    /api/v1/programs/content/{path}     — read file content
    PUT    /api/v1/programs/content/{path}     — write file content

Every ``path`` is relative to ``nc_files/`` and may contain folders
(``project/part.ngc``) — programs of one project live together.
"""

import logging
from typing import List, Optional

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from mappers.files import FileEntryMapper
from models.FileModels import FileEntryResponse

from services import ProgramFileService, get_program_service
from services.gcode_thumbnail import extract_thumbnail

logger = logging.getLogger("backend.routers.files")

router = APIRouter(prefix="/api/v1/programs", tags=["Program Files"])

# Slicer thumbnails always live in the first few KB of the file, well
# below this cap — the head-scan never loads multi-MB programs.
THUMBNAIL_HEAD_BYTES = 512 * 1024


class UploadFileResponse(BaseModel):
    """Response returned after a successful file upload."""

    status: str = Field(..., description="'ok', or 'converting' (the listing shows it until it is stored)")
    filename: str = Field(..., description="Sanitized filename that was stored on disk")
    message: str = Field(..., description="Human-readable upload confirmation")


class StatusMessageResponse(BaseModel):
    """Response containing a status string and an informational message."""

    status: str = Field(..., description="Outcome summary (e.g., 'success')")
    message: str = Field(..., description="Human-readable confirmation message")


class FileThumbnailResponse(BaseModel):
    """Largest slicer-embedded thumbnail found in a G-code file.

    ``data_url`` is ``None`` when the file carries no embedded
    thumbnail (the frontend then shows a generic icon).
    """

    data_url: Optional[str] = Field(
        None,
        description="'data:image/png;base64,…' URL for an <img> tag, or None when the file has no embedded thumbnail.",
    )
    width: Optional[int] = Field(None, description="Embedded thumbnail width in pixels.")
    height: Optional[int] = Field(None, description="Embedded thumbnail height in pixels.")


@router.get(
    "",
    summary="List Files",
    description="Returns a list of all G-code files in the nc_files directory.",
    operation_id="listFiles",
    response_model=List[FileEntryResponse],
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def list_files() -> List[FileEntryResponse]:
    """List G-code files via :class:`ProgramFileService`."""
    try:
        service: ProgramFileService = get_program_service()
        return FileEntryMapper.to_responses(service.list_program_files())
    except Exception as exc:  # noqa: BLE001 - last-resort guard
        logger.error("Failed to list files: %s", exc)
        raise HTTPException(status_code=500, detail="Failed to list files.") from exc


@router.post(
    "/upload",
    summary="Upload File",
    description="Uploads a G-code file to the nc_files directory.",
    operation_id="uploadFile",
    response_model=UploadFileResponse,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def upload_file(
    file: UploadFile = File(...),
    directory: str = Form("", description="Folder under nc_files/ to store the file in ('' = top level)."),
) -> UploadFileResponse:
    """Persist an uploaded G-code file via :class:`ProgramFileService`."""
    service: ProgramFileService = get_program_service()
    try:
        # Only the uploaded file's own name counts (no client-side
        # folders); ``safe_join`` rejects ``..`` traversal in either part.
        name = service.safe_join(file.filename or "").name
        safe_filename = "/".join(p for p in (directory.strip("/"), name) if p)
        service.safe_join(safe_filename)
        if not name:
            raise ValueError("empty filename")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid filename.") from exc

    try:
        payload = file.file.read()
        # converted on a thread: a big print takes a while on a small host
        safe_filename = service.save_upload(safe_filename, payload, background=True)
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - last-resort guard
        logger.error("Failed to upload file %s: %s", safe_filename, exc)
        raise HTTPException(status_code=500, detail="Failed to upload file.") from exc
    finally:
        file.file.close()

    converting = service.conversion_state(safe_filename) is not None
    return UploadFileResponse(
        status="converting" if converting else "ok",
        filename=safe_filename,
        message=(f"Uploaded — converting {safe_filename}." if converting
                 else f"Uploaded {safe_filename} successfully."),
    )


class ProgramFolderRequest(BaseModel):
    """Body of ``POST /api/v1/programs/folder``."""

    path: str = Field(..., description="New folder, relative to nc_files/ (e.g. 'project' or 'project/v2')")


class ProgramMoveRequest(BaseModel):
    """Body of ``PUT /api/v1/programs/rename`` and ``POST /api/v1/programs/copy``."""

    source: str = Field(..., description="Existing file or folder, relative to nc_files/")
    destination: str = Field(..., description="New path, relative to nc_files/ (must not exist yet)")


# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def _entry_errors(action: str, path: str, call) -> None:
    """Run ``call`` with the shared error → HTTP status mapping."""
    try:
        call()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"Not found: {path}") from exc
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - last-resort guard
        logger.error("Failed to %s %s: %s", action, path, exc)
        raise HTTPException(status_code=500, detail=f"Failed to {action} {path}.") from exc


@router.post(
    "/folder",
    summary="Create Folder",
    description="Create a folder (and missing parents) under nc_files — e.g. one per project.",
    operation_id="createProgramFolder",
    response_model=StatusMessageResponse,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def create_folder(payload: ProgramFolderRequest) -> StatusMessageResponse:
    service: ProgramFileService = get_program_service()
    _entry_errors("create", payload.path, lambda: service.create_directory(payload.path))
    return StatusMessageResponse(status="success", message=f"Created {payload.path}")


@router.put(
    "/rename",
    summary="Move / Rename File or Folder",
    description="Move or rename a file or folder under nc_files. Never overwrites (409).",
    operation_id="moveProgramEntry",
    response_model=StatusMessageResponse,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def move_entry(payload: ProgramMoveRequest) -> StatusMessageResponse:
    service: ProgramFileService = get_program_service()
    _entry_errors("move", payload.source, lambda: service.rename(payload.source, payload.destination))
    return StatusMessageResponse(status="success", message=f"Moved {payload.source} -> {payload.destination}")


@router.post(
    "/copy",
    summary="Copy File or Folder",
    description="Copy a file or a whole folder under nc_files. Never overwrites (409).",
    operation_id="copyProgramEntry",
    response_model=StatusMessageResponse,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def copy_entry(payload: ProgramMoveRequest) -> StatusMessageResponse:
    service: ProgramFileService = get_program_service()
    _entry_errors("copy", payload.source, lambda: service.copy(payload.source, payload.destination))
    return StatusMessageResponse(status="success", message=f"Copied {payload.source} -> {payload.destination}")


@router.delete(
    "/{filename:path}",
    summary="Delete File or Folder",
    description=(
        "Deletes a G-code file or a folder under nc_files. A folder with "
        "content needs recursive=true (the UI asks the operator first)."
    ),
    operation_id="deleteFile",
    response_model=StatusMessageResponse,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def delete_file(filename: str, recursive: bool = False) -> StatusMessageResponse:
    """Delete a G-code file or folder via :class:`ProgramFileService`."""
    service: ProgramFileService = get_program_service()
    try:
        service.delete_file(filename, recursive=recursive)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="File not found.") from exc
    except IsADirectoryError as exc:
        raise HTTPException(status_code=400, detail=f"Folder is not empty: {filename}") from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - last-resort guard
        logger.error("Failed to delete file %s: %s", filename, exc)
        raise HTTPException(status_code=500, detail="Failed to delete file.") from exc
    return StatusMessageResponse(status="success", message=f"Deleted {filename}")


@router.get(
    "/thumbnail/{filename:path}",
    summary="Get File Thumbnail",
    description=(
        "Extracts the largest slicer-embedded thumbnail (the "
        "'; thumbnail begin/end' base64 comment block that Cura / "
        "PrusaSlicer / OrcaSlicer write at the top of the file). Only "
        "the first 512 KB of the file is scanned, so multi-megabyte "
        "programs cost nothing to preview. Returns data_url=None for "
        "files without an embedded thumbnail."
    ),
    operation_id="getFileThumbnail",
    response_model=FileThumbnailResponse,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def get_file_thumbnail(filename: str) -> FileThumbnailResponse:
    """Extract the slicer-embedded thumbnail via head-scan.

    Errors map to actionable HTTP statuses:

    * ``ValueError`` (path-safety violation) → ``400``
    * ``FileNotFoundError`` → ``404``
    * any other unexpected error → ``500``
    """
    service: ProgramFileService = get_program_service()
    try:
        head = service.read_head(filename, THUMBNAIL_HEAD_BYTES)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid file path.") from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="File not found.") from exc
    except Exception as exc:  # noqa: BLE001 - last-resort guard
        logger.error("Failed to read file head %s: %s", filename, exc)
        raise HTTPException(status_code=500, detail="Failed to read file.") from exc

    thumb = extract_thumbnail(head.decode("utf-8", errors="ignore"))
    return FileThumbnailResponse(**(thumb or {}))


@router.get(
    "/content/{filename:path}",
    summary="Read File Content",
    description=(
        "Returns the raw text content of a G-code file (``text/plain``, "
        "streamed from disk). Used by the frontend to populate the editor "
        "when the user clicks Edit, and by the 3D preview."
    ),
    operation_id="readFile",
    response_class=FileResponse,
    responses={200: {"content": {"text/plain": {"schema": {"type": "string"}}}}},
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def read_file(filename: str) -> FileResponse:
    """Stream a G-code file's text via :class:`ProgramFileService`.

    A JSON string of a 30 MB program was built in memory, escaped and
    parsed again on a CB1 (§2 of the overload analysis); the file now
    goes out as it is on disk.

    Errors map to actionable HTTP statuses:

    * ``ValueError`` (path-safety violation) -> ``400``
    * ``FileNotFoundError`` -> ``404``
    """
    service: ProgramFileService = get_program_service()
    try:
        target = service.resolve_program_path(filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid file path.") from exc
    if not target.is_file():
        raise HTTPException(status_code=404, detail="File not found.")
    return FileResponse(target, media_type="text/plain; charset=utf-8")


class GCodeContentPayload(BaseModel):
    """Body of ``PUT /api/v1/programs/content/{filename}``."""

    content: str = Field(
        ...,
        description="Full UTF-8 text content of the G-code file.",
    )


@router.put(
    "/content/{filename:path}",
    summary="Write File Content",
    description=(
        "Overwrite the text content of a G-code file. Mirrors the "
        "machineconfig ``PUT /profiles/content/{path}`` shape so the "
        "frontend editor can use one code path for both kinds of "
        "file."
    ),
    operation_id="writeFile",
    response_model=StatusMessageResponse,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def write_file(filename: str, payload: GCodeContentPayload) -> StatusMessageResponse:
    """Overwrite a G-code file's text content via :class:`ProgramFileService`.

    Errors map to actionable HTTP statuses:

    * ``ValueError`` (path-safety violation) â†’ ``400``
    * ``FileNotFoundError`` â†’ ``404``
    * ``PermissionError`` (read-only file) â†’ ``403``
    * any other unexpected error â†’ ``500``
    """
    service: ProgramFileService = get_program_service()
    try:
        service.write_file(filename, payload.content, overwrite=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid file path.") from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="File not found.") from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - last-resort guard
        logger.error("Failed to write file %s: %s", filename, exc)
        raise HTTPException(status_code=500, detail="Failed to write file.") from exc
    return StatusMessageResponse(status="success", message=f"Saved {filename}")
