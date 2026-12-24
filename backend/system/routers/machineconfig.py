"""HTTP router for the machineconfig module.

Endpoint groups (mounted by the registry under
``/api/v1/modules/machineconfig``):

* **Profiles CRUD** — full hierarchical read/write of
  ``machine_config/profiles`` (list, read, write, create folder,
  create file, delete, rename). Backed by
  :class:`ConfigFileService`. Each listed file also carries
  ``has_marker`` — whether it contains the ``#Start`` token, a purely
  cosmetic readiness badge in the frontend explorer.
* **Machines (template generation + CRUD)** — ``POST
  /machines/generate`` parses a profile and writes the per-machine
  template set (``machine.cfg``, ``hardware.json``, ``machine.ini``,
  ``machine.hal``, ``custom.hal``, ``webgui_connections.hal``,
  ``tool.tbl``) under ``machine_config/machines/<name>/configs/``;
  the remaining ``/machines/...`` endpoints mirror the profiles CRUD
  surface for hand-editing the generated templates. Backed by
  :mod:`services.machinetemplates`.
* **M-codes** — ``GET/PUT/DELETE /m-codes/...`` exposes the bare
  ``M<num>`` files under ``machine_config/m_codes/`` so the
  universal editor can edit them the same way it edits
  ``.cfg`` / ``.ini`` profiles. Backed by
  :class:`MCodeFileService` (same instance the macros module's
  ``?kind=mcode`` path uses).

The router is intentionally a thin HTTP wrapper: every filesystem
operation is delegated to the corresponding service.

A previous revision of this router also exposed a pluggable
``Compiler`` framework (``GET /compilers``, ``POST /compile``,
``GET /staged`` + content) that translated a profile into a Remora
``config.txt`` flash payload staged under
``machine_config/ready_for_deploy``. That framework — and the
Remora-specific flashing concept generally — has been retired in
favour of the template generator above.

A later revision also had a ``machine_config/active`` deploy step
(``GET /active`` + content, ``POST /deploy``, ``GET /machine-name``)
that copied a generated machine's templates into a fixed ``active/``
    folder before starting. That's gone too: a machine's config now
    lives directly under ``machine_config/machines/<name>/`` and is
    addressed by name — see
    ``MachineLifecycleService.start()``/``machine_ini()`` (system
    service) and ``HardwareConfigService`` (machine backend) /
    ``domain_file_services.paths.default_machine_hardware_json``
    (shared) for how the machine backend resolves the *current* machine's
    ``hardware.json`` without either app depending on the other's
    process being up.
"""

from __future__ import annotations

import logging
from typing import List, Optional

from fastapi import APIRouter, Body, FastAPI, HTTPException, Path, Query, Request, Response, UploadFile, File
from fastapi.responses import JSONResponse

from mappers.files import FileEntryMapper
from models.machineconfig.MachineConfigApiModels import (
    BoardUploadRequest,
    CopyRequest,
    CreateEntryRequest,
    DirectoryListing,
    GenerateRequest,
    GenerateResponse,
    MCodeContentResponse,
    MCodeListResponse,
    MCodeStatusMessage,
    MCodeWriteRequest,
    MachineFile,
    ProfileContent,
    ProfileWriteRequest,
    RenameRequest,
    StatusMessage,
)

from exceptions import BadRequestError, ConflictError, NotFoundError
from services import (
    ConfigFileService,
    MCodeFileService,
    MachineFileService,
    get_config_service,
    get_machine_service,
    get_mcode_service,
)
from services.machinetemplates import (
    MachineExistsError,
    MachineInvalidError,
    MainMachineProtectedError,
    generate_machine_templates,
)
from services.MachineLifecycleService import get_machine_lifecycle_service
from MachineConfigParser import ConfigValidationError

logger = logging.getLogger("backend.machineconfig_service")

router = APIRouter(
    prefix="/api/v1/modules/machineconfig",
    tags=["modules:machineconfig"],
)


# ---------------------------------------------------------------------- #
# Structured-error exception handler                                      #
# ---------------------------------------------------------------------- #
#
# Compile-time validation errors (e.g. ``DuplicateStepperPinError``) are
# raised deep inside the compiler pipeline. Catching them at the
# ``compile_profile`` endpoint boundary would only catch *this*
# endpoint; the issue (and the operator-facing toast channel) expects
# the structured shape to be available everywhere a parser error can
# surface. A FastAPI exception handler covers the whole router at once.
#
# Response body shape (issue #99, acceptance criteria):
#
#     {
#         "error": {
#             "section": "<section name>",
#             "key":     "<keyword within section>",
#             "line":    <int | null>,
#             "message": "<human-readable message>",
#             "kind":    "<stable discriminator>"
#         }
#     }
#
# The ``message`` field is the same string the legacy ``detail`` field
# used to carry, so callers that previously read the error string can
# locate it via ``body.error.message``. The HTTP status is ``400`` for
# every :class:`ConfigValidationError` — the operator supplied invalid
# input; retrying without changes will keep failing.


# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def register_exception_handlers(app: FastAPI) -> None:
    """Attach the structured-error handler to ``app``.

    Called from the module's :meth:`on_load` hook because
    :class:`APIRouter` does not expose ``add_exception_handler`` in
    this FastAPI version. The handler is registered against the
    :class:`ConfigValidationError` class so every subclass
    (``UndefinedKeywordError``, ``MissingRequiredKeywordError``,
    ``InvalidValueError``, ``UnknownStepperError``, and the new
    ``DuplicateStepperPinError``) is caught by the same code path.

    Idempotent: re-registering the same handler class on the same
    FastAPI app replaces the previous handler, so the call is safe
    under the ``--reload`` lifecycle.
    """

    app.add_exception_handler(
        ConfigValidationError, _config_validation_exception_handler
    )


# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
async def _config_validation_exception_handler(
    request: Request, exc: ConfigValidationError
) -> JSONResponse:
    """Render :class:`ConfigValidationError` as a structured 4xx body.

    The handler is intentionally minimal — it never logs at WARN/ERROR
    because validation errors are operator-actionable, not server-side
    failures. ``logger.debug`` keeps a breadcrumb for the curious.
    """

    logger.debug(
        "ConfigValidationError on %s %s: %s",
        request.method,
        request.url.path,
        exc.to_dict(),
    )
    return JSONResponse(status_code=400, content={"error": exc.to_dict()})


# ---------------------------------------------------------------------- #
# Helpers                                                                 #
# ---------------------------------------------------------------------- #


#: Marker substring flagging a profile as "ready" — purely a cosmetic
#: badge in the frontend explorer (``ProfilesExplorer.vue``) today;
#: no endpoint gates on it. Matches the historical compiler default.
PROFILE_MARKER = "#Start"


# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def _has_marker(path, *, max_bytes: int = 8192) -> bool:
    """Return ``True`` when ``path`` contains :data:`PROFILE_MARKER`.

    Reads only the first ``max_bytes`` of the file so a large config
    doesn't pay a full scan.
    """
    if not path.is_file() or path.suffix.lower() != ".cfg":
        return False
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            head = handle.read(max_bytes)
    except OSError:
        return False
    return PROFILE_MARKER in head


# ---------------------------------------------------------------------- #
# Profiles CRUD                                                           #
# ---------------------------------------------------------------------- #


@router.get(
    "/profiles/tree",
    summary="List profiles tree",
    description="Flat listing of every file/folder under machine_config/profiles.",
    response_model=DirectoryListing,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def get_profiles_tree() -> DirectoryListing:
    """Return the entire ``profiles/`` tree as a flat list."""
    service: ConfigFileService = get_config_service()
    entries = service.list_files()
    for entry in entries:
        if entry.kind != "file":
            continue
        try:
            target = service.safe_join(entry.path)
        except ValueError:
            entry.has_marker = False
            continue
        entry.has_marker = _has_marker(target)
    return DirectoryListing(
        root="profiles",
        entries=FileEntryMapper.to_responses(entries),
    )


@router.get(
    "/profiles/content",
    summary="Read a profile file",
    description=(
        "Return the raw text content of a file inside "
        "machine_config/profiles. The relative path is supplied "
        "as the ``path`` query parameter so URL-encoded slashes "
        "do not get stripped by the dev-server proxy."
    ),
    response_model=ProfileContent,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def read_profile(path: str) -> ProfileContent:
    """Read a profile file by relative path.

    ``path`` is a query parameter rather than a path segment —
    URL-encoded slashes (``%2F``) inside a path segment were being
    dropped by the Vite dev-server proxy. Query strings travel
    intact, so nested paths like ``machine/axis.cfg`` survive
    end-to-end.
    """
    service: ConfigFileService = get_config_service()
    try:
        content = service.read_file(path)
    except FileNotFoundError as exc:
        raise NotFoundError(f"Profile not found: {path}") from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return ProfileContent(path=path, content=content)


@router.put(
    "/profiles/content",
    summary="Save a profile file",
    description=(
        "Overwrite the content of a profile file inside "
        "machine_config/profiles. The relative path is supplied "
        "as the ``path`` query parameter so URL-encoded slashes "
        "do not get stripped by the dev-server proxy."
    ),
    response_model=StatusMessage,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def save_profile(path: str, payload: ProfileWriteRequest) -> StatusMessage:
    """Persist ``payload.content`` to ``profiles/<path>``.

    Same query-parameter rationale as :func:`read_profile`.
    """
    service: ConfigFileService = get_config_service()
    try:
        service.write_file(path, payload.content, overwrite=True)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return StatusMessage(status="ok", message=f"Saved {path}")


@router.post(
    "/profiles/folder",
    summary="Create a profiles folder",
    description="Create a folder (and any missing parents) under machine_config/profiles.",
    response_model=StatusMessage,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def create_folder(payload: CreateEntryRequest) -> StatusMessage:
    service: ConfigFileService = get_config_service()
    try:
        service.create_directory(payload.path)
    except FileExistsError as exc:
        raise ConflictError(f"Already exists: {payload.path}") from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return StatusMessage(status="ok", message=f"Created folder {payload.path}")


@router.post(
    "/profiles/file",
    summary="Create a profiles file",
    description="Create an empty (or stub-seeded) file under machine_config/profiles.",
    response_model=StatusMessage,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def create_file(payload: CreateEntryRequest) -> StatusMessage:
    service: ConfigFileService = get_config_service()
    try:
        service.write_file(payload.path, "", overwrite=False)
    except FileExistsError as exc:
        raise ConflictError(f"Already exists: {payload.path}") from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return StatusMessage(status="ok", message=f"Created file {payload.path}")


@router.post(
    "/profiles/upload",
    summary="Upload a profile file",
    description=(
        "Upload a file into a directory under machine_config/profiles. "
        "The relative path is supplied as the ``path`` query parameter."
    ),
    response_model=StatusMessage,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
async def upload_profile(path: str, file: UploadFile = File(...)) -> StatusMessage:
    service: ConfigFileService = get_config_service()
    try:
        service.write_bytes(path, await file.read(), overwrite=True)
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return StatusMessage(status="ok", message=f"Uploaded {path}")


@router.post(
    "/profiles/copy",
    summary="Copy a profiles entry",
    description="Copy a file or a whole folder under machine_config/profiles. Never overwrites (409).",
    response_model=StatusMessage,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def copy_profiles_entry(payload: CopyRequest) -> StatusMessage:
    service: ConfigFileService = get_config_service()
    try:
        service.copy(payload.source, payload.destination)
    except FileNotFoundError as exc:
        raise NotFoundError(f"Not found: {payload.source}") from exc
    except FileExistsError as exc:
        raise ConflictError(f"Already exists: {payload.destination}") from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return StatusMessage(
        status="ok", message=f"Copied {payload.source} -> {payload.destination}"
    )


@router.put(
    "/profiles/rename",
    summary="Rename a profiles entry",
    description="Rename a file or folder under machine_config/profiles.",
    response_model=StatusMessage,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def rename_profile(payload: RenameRequest) -> StatusMessage:
    service: ConfigFileService = get_config_service()
    try:
        service.rename(payload.source, payload.destination)
    except FileNotFoundError as exc:
        raise NotFoundError(f"Not found: {payload.source}") from exc
    except FileExistsError as exc:
        raise ConflictError(f"Already exists: {payload.destination}") from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return StatusMessage(
        status="ok", message=f"Renamed {payload.source} -> {payload.destination}"
    )


@router.delete(
    "/profiles/entry",
    summary="Delete a profiles entry",
    description=(
        "Delete a file or folder under machine_config/profiles; a folder "
        "with content only with ``recursive=true``. "
        "The relative path is supplied as the ``path`` query "
        "parameter. The ``/entry`` suffix avoids a bare "
        "``DELETE /profiles`` endpoint, which is semantically "
        "confusing next to the listing endpoint."
    ),
    response_model=StatusMessage,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def delete_profile(path: str, recursive: bool = False) -> StatusMessage:
    service: ConfigFileService = get_config_service()
    try:
        service.delete(path, recursive=recursive)
    except FileNotFoundError as exc:
        raise NotFoundError(f"Not found: {path}") from exc
    except IsADirectoryError as exc:
        # ``FileService.delete`` raises ``IsADirectoryError`` when the
        # folder still has children — keep the legacy "remove contents
        # first" wording so the frontend toast stays informative.
        raise BadRequestError(f"Folder is not empty; remove contents first: {path}") from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return StatusMessage(status="ok", message=f"Deleted {path}")


# ---------------------------------------------------------------------- #
# Machines (template generation + CRUD)                                   #
# ---------------------------------------------------------------------- #
#
# The template-based replacement for the deprecated compiler. A profile
# generates a per-machine template set under ``machine_config/machines/``
# (machine.cfg copy, hardware.json, machine.ini + machine.hal templates).
# Every endpoint mirrors the profiles CRUD so the frontend explorer is a
# like-for-like clone. Files here are templates — writable on purpose.


@router.get(
    "/machines/tree",
    summary="List machines tree",
    description="Flat listing of every file/folder under machine_config/machines.",
    response_model=DirectoryListing,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def get_machines_tree() -> DirectoryListing:
    """Return the entire ``machines/`` tree as a flat list."""
    service: MachineFileService = get_machine_service()
    entries = service.list_files()
    return DirectoryListing(
        root="machines",
        entries=FileEntryMapper.to_responses(entries),
    )


# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def _running_main_machine() -> Optional[str]:
    lifecycle = get_machine_lifecycle_service()
    return lifecycle.default_machine() if lifecycle.is_running() else None


@router.post(
    "/machines/generate",
    summary="Generate machine templates",
    description=(
        "Generate the per-machine template set from a profile into "
        "machine_config/machines/<target_folder>/<stem>/configs/: a "
        "verbatim machine.cfg copy, the real hardware.json, and the "
        "compiled machine.ini / machine.hal, plus one config_<mcu>.txt "
        "per Remora board. Answers 409 when the machine already exists "
        "unless confirm_override is set, in which case the whole folder "
        "is replaced (the old configs/ is kept as configs.previous/). "
        "Answers 403, regardless of confirm_override, when the target is "
        "the main machine while LinuxCNC runs — stop it first. Answers 422 (kind "
        "machine_invalid, with every diagnostic) when the profile does "
        "not compile into a runnable machine; nothing is written then."
    ),
    response_model=GenerateResponse,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def generate_machine(payload: GenerateRequest) -> GenerateResponse:
    """Generate templates for ``payload.profile_path`` into machines/."""
    try:
        result = generate_machine_templates(
            payload.profile_path,
            target_folder=payload.target_folder or "",
            confirm_override=payload.confirm_override,
            config_service=get_config_service(),
            machine_service=get_machine_service(),
            # Only while LinuxCNC runs: replacing the files a running
            # session uses is the accident to block. Stopped, the main
            # machine regenerates like any other (409 confirm, backup).
            protected_machine=_running_main_machine(),
        )
    except FileNotFoundError as exc:
        raise NotFoundError(str(exc)) from exc
    except MainMachineProtectedError as exc:
        # Not a 409: there is no confirm_override retry that makes
        # this succeed. The frontend should show this as a hard stop,
        # not open the override-confirm modal.
        raise HTTPException(
            status_code=403,
            detail={
                "kind": "main_machine_protected",
                "machine": exc.machine,
                "message": str(exc),
            },
        ) from exc
    except MachineExistsError as exc:
        # Structured 409: the frontend opens the "machine already
        # exists — override?" confirm modal off ``kind`` and retries
        # with ``confirm_override: true``.
        raise HTTPException(
            status_code=409,
            detail={
                "kind": "machine_exists",
                "machine": exc.machine,
                "existing": exc.existing_files,
                "message": (
                    f"Machine '{exc.machine}' already exists. "
                    "Confirm to override the existing configuration."
                ),
            },
        ) from exc
    except MachineInvalidError as exc:
        # Structured 422: the profile parsed but is not a runnable
        # machine. Nothing was written; the frontend lists every
        # diagnostic behind the "!" next to Generate.
        raise HTTPException(
            status_code=422,
            detail={
                "kind": "machine_invalid",
                "machine": exc.machine,
                "message": str(exc),
                "diagnostics": [
                    {"code": d.code, "where": d.where, "message": d.message}
                    for d in exc.diagnostics
                ],
            },
        ) from exc
    except ConfigValidationError:
        # Structured parser envelope via the global handler (see
        # the compile endpoint for the ordering rationale).
        raise
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc

    machine_service: MachineFileService = get_machine_service()
    files: List[MachineFile] = []
    for rel in result.files:
        try:
            target = machine_service.safe_join(rel)
            size = target.stat().st_size if target.is_file() else 0
        except ValueError:
            size = 0
        files.append(
            MachineFile(name=rel.rsplit("/", 1)[-1], path=rel, size_bytes=size)
        )

    return GenerateResponse(
        status="ok",
        machine=result.machine,
        target_folder=result.target_folder,
        files=files,
    )


@router.get(
    "/machines/content",
    summary="Read a machine file",
    description=(
        "Return the raw text content of a file inside "
        "machine_config/machines. The relative path is supplied "
        "as the ``path`` query parameter so URL-encoded slashes "
        "do not get stripped by the dev-server proxy."
    ),
    response_model=ProfileContent,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def read_machine_file(path: str) -> ProfileContent:
    service: MachineFileService = get_machine_service()
    try:
        content = service.read_file(path)
    except FileNotFoundError as exc:
        raise NotFoundError(f"Machine file not found: {path}") from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return ProfileContent(path=path, content=content)


@router.put(
    "/machines/content",
    summary="Save a machine file",
    description=(
        "Overwrite the content of a file inside machine_config/machines. "
        "Machine files are templates — writable by design."
    ),
    response_model=StatusMessage,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def save_machine_file(path: str, payload: ProfileWriteRequest) -> StatusMessage:
    service: MachineFileService = get_machine_service()
    try:
        service.write_file(path, payload.content, overwrite=True)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return StatusMessage(status="ok", message=f"Saved {path}")


@router.post(
    "/machines/folder",
    summary="Create a machines folder",
    description="Create a folder (and any missing parents) under machine_config/machines.",
    response_model=StatusMessage,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def create_machine_folder(payload: CreateEntryRequest) -> StatusMessage:
    service: MachineFileService = get_machine_service()
    try:
        service.create_directory(payload.path)
    except FileExistsError as exc:
        raise ConflictError(f"Already exists: {payload.path}") from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return StatusMessage(status="ok", message=f"Created folder {payload.path}")


@router.post(
    "/machines/file",
    summary="Create a machines file",
    description="Create an empty file under machine_config/machines.",
    response_model=StatusMessage,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def create_machine_file(payload: CreateEntryRequest) -> StatusMessage:
    service: MachineFileService = get_machine_service()
    try:
        service.write_file(payload.path, "", overwrite=False)
    except FileExistsError as exc:
        raise ConflictError(f"Already exists: {payload.path}") from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return StatusMessage(status="ok", message=f"Created file {payload.path}")


@router.post(
    "/machines/upload",
    summary="Upload a machines file",
    description=(
        "Upload a file into a directory under machine_config/machines. "
        "The relative path is supplied as the ``path`` query parameter."
    ),
    response_model=StatusMessage,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
async def upload_machine_file(path: str, file: UploadFile = File(...)) -> StatusMessage:
    service: MachineFileService = get_machine_service()
    try:
        service.write_bytes(path, await file.read(), overwrite=True)
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return StatusMessage(status="ok", message=f"Uploaded {path}")


@router.post(
    "/machines/board-upload",
    summary="Upload a file to the machine's Remora board",
    description=(
        "Put config_<mcu>.txt or firmware.bin on the SD card of the machine's Remora SPI board "
        "with remora-upload, over the link its hardware.json declares (spidev, GPIO chip select, "
        "SPI clock). The board reboots; firmware.bin is then flashed by its SD bootloader. "
        "409 while LinuxCNC runs or a start/stop is in progress."
    ),
    response_model=StatusMessage,
    operation_id="uploadMachineFileToBoard",
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def upload_machine_file_to_board(payload: BoardUploadRequest) -> StatusMessage:
    try:
        file = get_machine_service().safe_join(payload.path)
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    output = get_machine_lifecycle_service().upload_to_board(file)
    return StatusMessage(status="ok", message=output or f"Uploaded {file.name} to the board")


@router.post(
    "/machines/copy",
    summary="Copy a machines entry",
    description="Copy a file or a whole folder under machine_config/machines. Never overwrites (409).",
    response_model=StatusMessage,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def copy_machines_entry(payload: CopyRequest) -> StatusMessage:
    service: MachineFileService = get_machine_service()
    try:
        service.copy(payload.source, payload.destination)
    except FileNotFoundError as exc:
        raise NotFoundError(f"Not found: {payload.source}") from exc
    except FileExistsError as exc:
        raise ConflictError(f"Already exists: {payload.destination}") from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return StatusMessage(
        status="ok", message=f"Copied {payload.source} -> {payload.destination}"
    )


@router.put(
    "/machines/rename",
    summary="Rename a machines entry",
    description="Rename a file or folder under machine_config/machines.",
    response_model=StatusMessage,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def rename_machine_entry(payload: RenameRequest) -> StatusMessage:
    service: MachineFileService = get_machine_service()
    try:
        service.rename(payload.source, payload.destination)
    except FileNotFoundError as exc:
        raise NotFoundError(f"Not found: {payload.source}") from exc
    except FileExistsError as exc:
        raise ConflictError(f"Already exists: {payload.destination}") from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return StatusMessage(
        status="ok", message=f"Renamed {payload.source} -> {payload.destination}"
    )


@router.delete(
    "/machines/entry",
    summary="Delete a machines entry",
    description=(
        "Delete a file or folder under machine_config/machines; a folder "
        "with content only with ``recursive=true``. "
        "The relative path is supplied as the ``path`` query parameter."
    ),
    response_model=StatusMessage,
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def delete_machine_entry(path: str, recursive: bool = False) -> StatusMessage:
    service: MachineFileService = get_machine_service()
    try:
        service.delete(path, recursive=recursive)
    except FileNotFoundError as exc:
        raise NotFoundError(f"Not found: {path}") from exc
    except IsADirectoryError as exc:
        raise BadRequestError(f"Folder is not empty; remove contents first: {path}") from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return StatusMessage(status="ok", message=f"Deleted {path}")


# ---------------------------------------------------------------------- #
# M-code endpoints                                                         #
# ---------------------------------------------------------------------- #
#
# The macros module fronts these files through ``?kind=mcode`` and
# ``ModulesMacrosService``. The mirror surface under the machineconfig
# router exists so the **universal editor** can read / write M-codes
# the same way it reads / writes ``.cfg`` / ``.ini`` files — the
# ``isProfilePath`` branch for ``^M\d+$`` names points at these
# endpoints. Both routes delegate to the same
# :class:`MCodeFileService`, so a single source-of-truth owns the
# filesystem state.
#
# Names: ``M100``-``M199`` programs and the REMAPs' ``.ngc`` files
# (:class:`MCodeFileService`'s two patterns, also used by the macros
# router); anything else is a ``400``.


# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def _validate_mcode_name(name: str, *, program_only: bool = False) -> str:
    """Return ``name`` if it is ``M100``-``M199`` or, unless
    ``program_only`` (delete), a REMAP's ``<name>.ngc``.

    Raises:
        HTTPException: ``400`` for anything that doesn't match.
    """
    allowed = MCodeFileService.MCODE_NAME if program_only else MCodeFileService.FILE_NAME
    if not allowed.match(name):
        raise BadRequestError(
            f"invalid M-code name: {name!r} "
            + ("(only M100-M199 can be deleted)" if program_only else "(M100-M199 or <name>.ngc)")
        )
    return name


@router.get(
    "/m-codes/list",
    summary="List M-codes",
    description=(
        "Return every ``M<num>`` program and ``.ngc`` subroutine under "
        "``machine_config/m_codes/`` (LinuxCNC's ``USER_M_PATH``). Sorted by name."
    ),
    response_model=MCodeListResponse,
    operation_id="listMCodes",
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def list_mcodes() -> MCodeListResponse:
    """List M-codes via :class:`MCodeFileService`."""
    service: MCodeFileService = get_mcode_service()
    entries = sorted(
        (entry for entry in service.list_files() if entry.kind == "file"),
        key=lambda entry: entry.name,
    )
    return MCodeListResponse(mcodes=FileEntryMapper.to_responses(entries))


@router.get(
    "/m-codes/content",
    summary="Read M-code content",
    description=(
        "Return the raw text content of the requested ``M<num>`` "
        "file. The query parameter carries the bare name (no "
        "path / no extension). Returns ``404`` for missing files "
        "and ``400`` for out-of-range names."
    ),
    operation_id="readMCode",
    response_model=MCodeContentResponse,
    responses={
        400: {"description": "Invalid M-code name."},
        404: {"description": "No M-code with that name."},
    },
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def read_mcode(
    path: str = Query(
        ...,
        description="``M100``-``M199`` or a REMAP's file, e.g. ``ams_change.ngc``.",
    ),
) -> MCodeContentResponse:
    """Read a single M-code file by relative name."""
    _validate_mcode_name(path)
    service: MCodeFileService = get_mcode_service()
    try:
        target = service.safe_join(path)
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    if not target.exists():
        raise NotFoundError(f"M-code not found: {path}")
    return MCodeContentResponse(path=path, content=target.read_text(encoding="utf-8"))


@router.put(
    "/m-codes/content",
    summary="Write M-code content",
    description=(
        "Persist ``payload.content`` atomically as the requested "
        "``M<num>`` file. The body is the raw text content (UTF-8). "
        "Returns ``400`` for an out-of-range name and ``422`` for "
        "a zero-byte payload — the latter mirrors the macros "
        "router's FastAPI behaviour and is normalised by the "
        "frontend (``\\\\n`` sentinel)."
    ),
    operation_id="writeMCode",
    response_model=MCodeStatusMessage,
    responses={
        400: {"description": "Invalid M-code name."},
        422: {"description": "Zero-byte payload."},
    },
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def write_mcode(
    payload: MCodeWriteRequest = Body(...),
    path: str = Query(
        ...,
        description="``M100``-``M199`` or a REMAP's file, e.g. ``ams_change.ngc``.",
    ),
) -> MCodeStatusMessage:
    """Write an M-code file atomically."""
    _validate_mcode_name(path)
    service: MCodeFileService = get_mcode_service()
    try:
        service.write_file(path, payload.content)
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    # :meth:`FileService.write_file` returns ``None`` (stdlib
    # ``Path.write_text`` parity); the byte size is read off the
    # on-disk stat. ``target.exists()`` is checked so a vanished
    # file surfaces as ``0 bytes`` rather than an exception.
    target = service.safe_join(path)
    size = target.stat().st_size if target.exists() else 0
    return MCodeStatusMessage(
        status="ok",
        message=f"Saved {path} ({size} bytes).",
    )


@router.delete(
    "/m-codes/{name}",
    summary="Delete M-code",
    description=(
        "Remove the named ``M<num>`` file from disk. Returns "
        "``204`` on success, ``404`` for missing, and ``400`` for "
        "out-of-range names."
    ),
    status_code=204,
    operation_id="deleteMCode",
    response_class=Response,
    responses={
        204: {"description": "M-code deleted."},
        404: {"description": "No M-code with that name."},
        400: {"description": "Invalid M-code name."},
    },
)
# @intent:INT-0048 System-backend routers are thin HTTP wrappers over services, permissioned by the route table
def delete_mcode(
    name: str = Path(
        ...,
        description="Bare M-code name, e.g. ``M101``. Must match ``^M1\\d{2}$``.",
    ),
) -> Response:
    """Delete the named M-code from disk."""
    _validate_mcode_name(name, program_only=True)
    service: MCodeFileService = get_mcode_service()
    try:
        target = service.safe_join(name)
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    if not target.exists():
        raise NotFoundError(f"M-code not found: {name}")
    target.unlink()
    return Response(status_code=204)


__all__ = ["router"] 
