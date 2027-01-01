import re
from pathlib import Path
from typing import List, Optional

from . import paths
from .FileService import FileMetadata, FileService


class MCodeFileService(FileService):
    """LinuxCNC's custom M-codes: the user M-code programs ``M100``-``M199``
    and the ``.ngc`` subroutines the REMAPs (``M600``, ``M640``-``M644``) run.

    The defaults in ``machine_config/m_codes/`` are read only. This service's
    root is the operator's folder ``user/`` in it; a file there replaces the
    default of the same name (LinuxCNC searches ``user/`` first)."""

    #: A user M-code program.
    MCODE_NAME = re.compile(r"^M1\d{2}$")
    #: What is listed, read and edited: those and the ``.ngc`` subroutines.
    FILE_NAME = re.compile(r"^(?:M1\d{2}|[a-z][a-z0-9_]{0,59}\.ngc)$")

    # @intent:INT-0129 Manages LinuxCNC custom M-codes in machine_config/m_codes/
    @classmethod
    def mcode_filter(cls, name: str) -> bool:
        return bool(cls.FILE_NAME.match(name))

    def __init__(self, root: Optional[Path] = None) -> None:
        """``root``: the folder of the defaults."""
        self._defaults = FileService(root or paths.M_CODES_DIR)
        self._defaults.default_read_only = True
        super().__init__(self._defaults.root / paths.USER_M_CODES_DIR.name)
        self.filename_filter = self._defaults.filename_filter = self.mcode_filter

    # @intent:INT-0129 Manages LinuxCNC custom M-codes in machine_config/m_codes/
    def has_default(self, name: str) -> bool:
        return self.mcode_filter(name) and self._defaults.file_exists(name)

    # @intent:INT-0129 Manages LinuxCNC custom M-codes in machine_config/m_codes/
    def list_files(self, subpath: str = "") -> List[FileMetadata]:
        """The files LinuxCNC runs: the operator's, and the defaults
        (``read_only``) they do not replace."""
        entries = [*self._defaults.list_files(), *super().list_files()]
        by_name = {entry.name: entry for entry in entries if entry.kind == "file" and entry.parent is None}
        return [by_name[name] for name in sorted(by_name)]

    # @intent:INT-0129 Manages LinuxCNC custom M-codes in machine_config/m_codes/
    def read_file(self, filepath: str) -> str:
        """The file LinuxCNC runs: the operator's, else the default."""
        if self.file_exists(filepath):
            return super().read_file(filepath)
        return self._defaults.read_file(filepath)

    # @intent:INT-0129 Manages LinuxCNC custom M-codes in machine_config/m_codes/
    def write_file(self, filepath: str, content: str, overwrite: bool = True) -> None:
        """LinuxCNC only finds user M-code programs that are executable."""
        super().write_file(filepath, content, overwrite)
        target = self.safe_join(filepath)
        if self.MCODE_NAME.match(target.name):
            target.chmod(target.stat().st_mode | 0o111)

    # @intent:INT-0129 Manages LinuxCNC custom M-codes in machine_config/m_codes/
    def delete(self, path: str, recursive: bool = False) -> None:
        """Delete the operator's file; a default it replaced is used again."""
        if not self.file_exists(path) and self.has_default(path):
            raise ValueError(f"{path} is a default M-code and cannot be deleted")
        super().delete(path, recursive)
