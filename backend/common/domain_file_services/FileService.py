"""Base :class:`FileService` for the layered filesystem architecture.

Issue #49 funnels every router-level filesystem call through a small
family of service objects so the routers can stay thin HTTP wrappers.
The base class is the generic, reusable primitive; the domain
subclasses (:class:`ConfigFileService`, :class:`ProgramFileService`,
:class:`MachineFileService`, :class:`MCodeFileService`,
:class:`MacroFileService`) live in sibling modules and add the small
bits of policy (read-only mode, profile filtering, G-code
extensions) that each root needs.

Scope (mirrors the original ``backend/modules/machineconfig/filesystem.py``
helpers that this class replaces):

* ``list_files(subpath="")`` — flat listing with size, mtime, and a
  ``read_only`` boolean driven by the service-level
  :attr:`default_read_only` policy. POSIX mode bits are no longer
  consulted — see :meth:`_is_path_read_only` for the rationale.
* ``read_file(filepath)`` — return raw text content.
* ``write_file(filepath, content, overwrite=True)`` — create or
  overwrite. Honors the ``read_only`` flag for the staged/active
  roots by raising :class:`PermissionError`.
* ``create_directory(dirpath)`` — recursive ``mkdir``.
* ``delete(path)`` — unlink files and empty folders.
* ``set_read_only(filepath, read_only=True)`` — no-op kept for API
  parity. The previous implementation flipped POSIX write bits via
  :func:`os.chmod`, which the backend no longer relies on.

Path safety stays minimal (the ``safe_join`` invariant from
``filesystem.py``): a path that escapes the root raises
:class:`ValueError` so the router can surface a ``400`` to the
frontend. A full traversal hardening pass is out of scope for
issue #49 (and explicitly so for issue #41).
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, List, Optional

logger = logging.getLogger("backend.services.file_service")


@dataclass
class FileMetadata:
    """Single entry inside a :meth:`FileService.list_files` listing.

    Mirrors the ``DirectoryEntry`` shape that the legacy
    ``filesystem.list_tree`` helper returned but adds the
    ``read_only`` flag (driven by the service-level
    :attr:`FileService.default_read_only` policy, *not* the on-disk
    POSIX bits) and an explicit ``modified`` ISO-8601 timestamp so
    the frontend does not have to re-stat every file.
    """

    name: str
    path: str
    parent: Optional[str]
    kind: str  # "file" | "folder"
    size_bytes: int = 0
    modified: Optional[str] = None
    read_only: bool = False
    has_marker: bool = False
    #: Programs: ``"converting"`` (an upload being converted in the
    #: background) / ``"failed"`` (its conversion failed: ``message``).
    status: Optional[str] = None
    message: Optional[str] = None
    extra: dict[str, Any] = field(default_factory=dict)

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": self.name,
            "path": self.path,
            "parent": self.parent,
            "kind": self.kind,
            "size_bytes": self.size_bytes,
            "modified": self.modified,
            "read_only": self.read_only,
            "has_marker": self.has_marker,
        }
        if self.extra:
            payload.update(self.extra)
        return payload


class FileService:
    """Generic, reusable filesystem operations for a single root.

    Subclasses override :attr:`default_read_only` and (optionally)
    :meth:`_is_allowed_member` to gate the policy that distinguishes
    the four domain roots. The HTTP surface never instantiates a
    bare :class:`FileService`; routers get a domain service via
    :func:`get_config_service` / :func:`get_program_service` /
    :func:`get_machine_service` / :func:`get_mcode_service` /
    :func:`get_macro_service`.
    """

    #: Default value for ``read_only`` when the root is brand new and
    #: no per-file flag has been computed. Subclasses flip this to
    #: ``True`` when a root should render the frontend's
    #: "write-protected" badge by default.
    default_read_only: bool = False

    #: Optional filter ``(name) -> bool`` that restricts the
    #: ``list_files`` output. Used by :class:`ConfigFileService`
    #: to only emit ``.cfg`` files at the top level and by
    #: :class:`ProgramFileService` to only emit ``.gcode`` /
    #: ``.ngc`` files.
    filename_filter: Optional[Callable[[str], bool]] = None

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        # Make sure the root exists; ``mkdir(exist_ok=True)`` is a
        # no-op when the directory is already there so it's safe to
        # call on every request without a separate "bootstrap" step.
        self.root.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ #
    # Path safety                                                         #
    # ------------------------------------------------------------------ #

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def safe_join(self, *parts: str) -> Path:
        """Join ``parts`` onto the root and assert the result stays under it.

        Mirrors ``machineconfig.filesystem.safe_join``
        so the contract is byte-for-byte identical for the existing
        call sites. The router still gets a :class:`ValueError` it
        can translate into HTTP 400.

        Backslashes are rejected on every OS: Windows treats them as a
        separator (``..\\..`` would escape), Linux as a filename
        character — the same request must not mean different things.
        """
        if any("\\" in part for part in parts):
            raise ValueError(f"Backslash in path {'/'.join(parts)!r} is not allowed")
        candidate = self.root.joinpath(*parts).resolve()
        root_resolved = self.root.resolve()
        try:
            candidate.relative_to(root_resolved)
        except ValueError as exc:
            raise ValueError(
                f"Path {candidate} escapes the allowed root {root_resolved}"
            ) from exc
        return candidate

    # ------------------------------------------------------------------ #
    # Listing                                                             #
    # ------------------------------------------------------------------ #

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def list_files(self, subpath: str = "") -> List[FileMetadata]:
        """Return a flat list of every file/folder under ``subpath``.

        The walk is deterministic (sorted by lower-cased path) so the
        frontend gets stable ordering across requests. Every entry
        inherits ``read_only`` from :attr:`default_read_only` - the
        staging service reports ``True`` for every file, the config /
        program services report ``False``. POSIX mode bits are
        intentionally ignored here.
        """
        base = self._resolve_listing_root(subpath)
        if not base.exists():
            return []

        entries: List[FileMetadata] = []
        for path in sorted(base.rglob("*"), key=lambda p: str(p).lower()):
            if self._is_excluded(path):
                continue

            rel = path.relative_to(self.root)
            parent_rel = str(rel.parent) if str(rel.parent) != "." else None
            kind = "folder" if path.is_dir() else "file"

            if kind == "file" and self.filename_filter is not None:
                if not self.filename_filter(path.name):
                    continue

            stat_result = path.stat() if path.exists() else None
            size_bytes = stat_result.st_size if (stat_result and path.is_file()) else 0
            modified = (
                datetime.fromtimestamp(stat_result.st_mtime).isoformat()
                if stat_result
                else None
            )
            read_only = self.default_read_only

            entries.append(
                FileMetadata(
                    name=path.name,
                    path=str(rel).replace(os.sep, "/"),
                    parent=parent_rel.replace(os.sep, "/") if parent_rel else None,
                    kind=kind,
                    size_bytes=size_bytes,
                    modified=modified,
                    read_only=read_only,
                )
            )
        return entries

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def _resolve_listing_root(self, subpath: str) -> Path:
        if not subpath:
            return self.root
        return self.safe_join(subpath)

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def _is_excluded(self, path: Path) -> bool:
        """Hook for subclasses to drop hidden / build artefacts."""
        return False

    # ------------------------------------------------------------------ #
    # Read / write                                                        #
    # ------------------------------------------------------------------ #

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def read_file(self, filepath: str) -> str:
        """Return the text content of ``filepath`` (relative to the root)."""
        target = self.safe_join(filepath)
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"File not found: {filepath}")
        return target.read_text(encoding="utf-8", errors="replace")

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def file_exists(self, filepath: str) -> bool:
        """Return ``True`` when ``filepath`` resolves to an existing file."""
        try:
            target = self.safe_join(filepath)
        except ValueError:
            return False
        return target.exists() and target.is_file()

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def write_file(self, filepath: str, content: str, overwrite: bool = True) -> None:
        """Create or overwrite ``filepath`` with ``content``.

        ``read_only`` roots (staged / active) raise
        :class:`PermissionError`; the router translates that into
        a 403. ``overwrite=False`` raises :class:`FileExistsError`
        when the target already exists.
        """
        target = self.safe_join(filepath)

        if target.exists() and not overwrite:
            raise FileExistsError(f"File already exists: {filepath}")

        if target.exists() and not target.is_file():
            raise ValueError(f"Not a file: {filepath}")

        if target.exists() and self._is_path_read_only(target):
            raise PermissionError(
                f"Refusing to overwrite read-only file: {filepath}"
            )

        target.parent.mkdir(parents=True, exist_ok=True)
        # ``newline=""`` disables Python's universal-newline
        # translation so a ``\n`` in ``content`` is written as a
        # literal ``\n`` on every platform — without it, text-mode
        # writes on Windows translate every ``\n`` to ``\r\n``,
        # silently corrupting G-code/macro/HAL files that must stay
        # LF-only for the (POSIX) LinuxCNC controller.
        target.write_text(content, encoding="utf-8", newline="")

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def write_bytes(self, filepath: str, data: bytes, overwrite: bool = True) -> None:
        """Binary sibling of :meth:`write_file` used by file uploads."""
        target = self.safe_join(filepath)
        if target.exists() and not overwrite:
            raise FileExistsError(f"File already exists: {filepath}")
        if target.exists() and self._is_path_read_only(target):
            raise PermissionError(
                f"Refusing to overwrite read-only file: {filepath}"
            )
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def _is_path_read_only(self, path: Path) -> bool:
        """Logical read-only policy for ``path``.

        Returns :attr:`default_read_only` regardless of the
        on-disk POSIX mode bits. Staged and active services
        expose a read-only API to the operator; profiles and
        programs do not. The previous implementation read
        ``stat().st_mode & 0o222`` and surfaced PermissionError
        / EACCES surprises whenever an external tool (or a
        previous compile run on a different account) flipped
        the bits on disk. The frontend already carries its
        own source-level read-only state for ``staged`` and
        ``active`` (``READ_ONLY_SOURCES`` in
        ``stores/editor.ts``), so the filesystem doesn't have to.
        """
        del path
        return self.default_read_only

    # ------------------------------------------------------------------ #
    # Directories                                                         #
    # ------------------------------------------------------------------ #

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def create_directory(self, dirpath: str) -> None:
        """Create ``dirpath`` (and any missing parents) under the root."""
        target = self.safe_join(dirpath)
        if target.exists():
            raise FileExistsError(f"Already exists: {dirpath}")
        target.mkdir(parents=True, exist_ok=False)

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def delete(self, path: str, recursive: bool = False) -> None:
        """Delete a file or folder under the root.

        A populated folder raises :class:`IsADirectoryError` unless
        ``recursive`` is set (the UI asks the operator first, naming
        what the folder still contains). The root itself is never
        deleted.
        """
        target = self.safe_join(path)
        if not target.exists():
            raise FileNotFoundError(f"Not found: {path}")
        if target.resolve() == self.root.resolve():
            raise ValueError("Refusing to delete the root folder")
        if target.is_dir():
            if recursive:
                import shutil

                shutil.rmtree(target)
                return
            try:
                target.rmdir()
            except OSError as exc:
                raise IsADirectoryError(
                    f"Folder is not empty; remove contents first: {path}"
                ) from exc
            return
        if self._is_path_read_only(target):
            raise PermissionError(f"Refusing to delete read-only file: {path}")
        target.unlink()

    # ------------------------------------------------------------------ #
    # Read-only toggling                                                  #
    # ------------------------------------------------------------------ #

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def set_read_only(self, filepath: str, read_only: bool = True) -> bool:
        """No-op kept for API parity.

        The backend no longer flips POSIX write bits — read-only
        state is the service-level :attr:`default_read_only`
        policy. Returns ``True`` to preserve the historical
        contract for callers like the legacy
        ``mark_staged_readonly`` shim; nothing is actually
        changed on disk.
        """
        del filepath, read_only
        return True

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def mark_tree_read_only(self, directory: Optional[Path] = None) -> int:
        """No-op kept for API parity.

        The backend no longer flips POSIX write bits on the
        staged tree — see :meth:`set_read_only` for the
        rationale. Returns ``0`` so callers that expect a
        count of entries processed continue to work without a
        signature break.
        """
        del directory
        return 0

    # ------------------------------------------------------------------ #
    # Tree management                                                     #
    # ------------------------------------------------------------------ #

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def clear_directory(self, directory: Optional[Path] = None) -> None:
        """Recursively empty ``directory`` while keeping the directory itself."""
        import shutil

        target = Path(directory) if directory is not None else self.root

        if target.exists():
            for entry in [target, *target.rglob("*")]:
                try:
                    entry.chmod(entry.stat().st_mode | 0o222)
                except OSError:
                    # We may not own the entry (different user, root-owned
                    # staging). The rmtree below will surface the actionable
                    # error pointing at the offending entry; do not mask it
                    # by raising here.
                    pass
            shutil.rmtree(target)

        target.mkdir(parents=True, exist_ok=True)

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def copy_tree(self, source: Path, destination: Optional[Path] = None) -> List[str]:
        """Copy every entry under ``source`` into ``destination``.

        ``destination`` defaults to the service root. Returns the
        basenames of the items copied (sorted) so the router can
        report them in the deploy response.
        """
        import shutil

        source_path = Path(source)
        dest_path = Path(destination) if destination is not None else self.root
        dest_path.mkdir(parents=True, exist_ok=True)

        copied: List[str] = []
        for item in source_path.iterdir():
            target = dest_path / item.name
            if item.is_dir():
                shutil.copytree(item, target)
            else:
                shutil.copy2(item, target)
            copied.append(item.name)
        return sorted(copied)

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def copy(self, source: str, destination: str) -> None:
        """Copy a file or a whole folder to ``destination`` under the root.

        Never overwrites: an existing ``destination`` raises
        :class:`FileExistsError`. A folder cannot be copied into itself.
        """
        import shutil

        src = self.safe_join(source)
        dst = self.safe_join(destination)
        if not src.exists():
            raise FileNotFoundError(f"Not found: {source}")
        if dst.exists():
            raise FileExistsError(f"Already exists: {destination}")
        if src.is_dir() and (dst.resolve() == src.resolve() or src.resolve() in dst.resolve().parents):
            raise ValueError(f"Cannot copy a folder into itself: {source} -> {destination}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def rename(self, source: str, destination: str) -> None:
        """Rename ``source`` to ``destination`` under the root.

        Both paths are validated against :meth:`safe_join` so a
        caller cannot escape the root.
        """
        src = self.safe_join(source)
        dst = self.safe_join(destination)
        if not src.exists():
            raise FileNotFoundError(f"Not found: {source}")
        if dst.exists():
            raise FileExistsError(f"Already exists: {destination}")
        if self._is_path_read_only(src):
            raise PermissionError(f"Refusing to rename read-only entry: {source}")
        if src.is_dir() and src.resolve() in dst.resolve().parents:
            raise ValueError(f"Cannot move a folder into itself: {source} -> {destination}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        src.rename(dst)

__all__ = [
    "FileMetadata",
    "FileService",
]
