"""Macro file CRUD — system-service half of the macros domain.

The two-service split divided the former monolithic ``MacrosService``
along its only hardware seam: list/read/write/delete/content stay in
the system service (pure filesystem, always available), while
``POST /{name}/start`` — which dispatches MDI commands over the NML
channel — lives in the machine backend's
:class:`services.program.MacroExecutionService` (machine).
"""
import logging

from exceptions import BadRequestError, NotFoundError


from domain_file_services import get_macro_service, get_mcode_service
from domain_file_services.FileService import FileMetadata
from domain_file_services.MCodeFileService import MCodeFileService
from mappers.files import FileEntryMapper
from models.MacroModels import MacroContentResponse, MacroListItem, MacroListResponse, MacroWriteResponse
from storage.MacroStorage import VALID_KINDS, MacroKind

logger = logging.getLogger("backend.macros_service")



class MacrosService:
    """Service handling macro read/write operations and domain validation."""

    def __init__(self):
        # We now grab the lazily-instantiated services via the factories
        self._macro_service = get_macro_service()
        self._mcode_service = get_mcode_service()

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def _validate_kind(self, kind: str) -> str:
        if kind not in VALID_KINDS:
            raise BadRequestError(f"Unknown macro kind: {kind!r}; expected one of {VALID_KINDS}")
        return kind

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def _validate_mcode_name(self, name: str) -> str:
        if not MCodeFileService.FILE_NAME.match(name):
            raise BadRequestError(f"Invalid M-code name: {name!r} (M100-M199 or <name>.ngc)")
        return name

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def _get_service(self, kind: str):
        """Route the file operation to the correct underlying domain FileService."""
        if kind == MacroKind.MCODE:
            return self._mcode_service
        return self._macro_service

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def _resolve_filename(self, name: str, kind: str) -> str:
        """Construct the physical filename based on the logical name and kind."""
        if kind == MacroKind.MCODE:
            return self._validate_mcode_name(name)
        return f"{name}.{kind}"

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def _storage_size(self, name: str, kind: str) -> int:
        service = self._get_service(kind)
        filename = self._resolve_filename(name, kind)
        try:
            target = service.safe_join(filename)
            return target.stat().st_size if target.exists() else 0
        except ValueError:
            return 0

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    @staticmethod
    def _list_item(entry: FileMetadata, macro_name: str, kind: str) -> MacroListItem:
        return MacroListItem(
            **FileEntryMapper.to_response(entry).model_dump(),
            macro_name=macro_name,
            macro_kind=kind,
        )

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def list_macros(self, kind: str) -> MacroListResponse:
        self._validate_kind(kind)
        service = self._get_service(kind)

        items = []
        for entry in service.list_files():
            if entry.kind != "file":
                continue

            if kind == MacroKind.MCODE:
                items.append(self._list_item(entry, entry.name, kind))
            else:
                ext = f".{kind}"
                if entry.name.endswith(ext):
                    items.append(self._list_item(entry, entry.name[:-len(ext)], kind))

        items.sort(key=lambda item: item.macro_name)
        return MacroListResponse(macros=items)

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def read_macro(self, name: str, kind: str) -> str:
        self._validate_kind(kind)
        service = self._get_service(kind)
        filename = self._resolve_filename(name, kind)

        try:
            target = service.safe_join(filename)
            if not target.exists():
                raise NotFoundError(f"{kind} not found: {name}")
            return target.read_text(encoding="utf-8")
        except ValueError as exc:
            raise BadRequestError(str(exc))

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def write_macro(self, name: str, kind: str, content: str) -> MacroWriteResponse:
        self._validate_kind(kind)
        service = self._get_service(kind)
        filename = self._resolve_filename(name, kind)

        try:
            service.write_file(filename, content)
            target = service.safe_join(filename)
            size = target.stat().st_size if target.exists() else 0
            return MacroWriteResponse(name=name, kind=kind, size=size)
        except ValueError as exc:
            raise BadRequestError(str(exc))

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def delete_macro(self, name: str, kind: str) -> None:
        self._validate_kind(kind)
        service = self._get_service(kind)
        filename = self._resolve_filename(name, kind)
        if kind == MacroKind.MCODE and not MCodeFileService.MCODE_NAME.match(name):
            raise BadRequestError(f"{name} belongs to a built-in M-code and cannot be deleted")

        try:
            target = service.safe_join(filename)
            if not target.exists():
                raise NotFoundError(f"{kind} not found: {name}")
            service.delete(filename)
        except ValueError as exc:
            raise BadRequestError(str(exc))

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def read_macro_content(self, name: str, kind: str) -> MacroContentResponse:
        content = self.read_macro(name, kind)
        return MacroContentResponse(
            name=name,
            kind=kind,
            content=content,
            size_bytes=self._storage_size(name, kind),
        )

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def write_macro_content(self, name: str, kind: str, content: str) -> MacroContentResponse:
        # Empty payloads land as "\n" to bypass text/plain body validator quirks
        safe_content = "\n" if content == "" else content
        write_result = self.write_macro(name, kind, safe_content)

        return MacroContentResponse(
            name=write_result.name,
            kind=write_result.kind,
            content=safe_content,
            size_bytes=write_result.size,
        )

# Singleton provider
_SERVICE_INSTANCE = None

# @intent:INT-0044 Every file root goes through one FileService with per-root policy
def get_macros_service() -> MacrosService:
    global _SERVICE_INSTANCE
    if _SERVICE_INSTANCE is None:
        _SERVICE_INSTANCE = MacrosService()
    return _SERVICE_INSTANCE