import re
from typing import Optional
from pathlib import Path
from .FileService import FileService
from . import paths

class MCodeFileService(FileService):
    """Manages LinuxCNC custom M-codes in ``machine_config/m_codes/``: the user
    M-code programs ``M100``-``M199`` and the ``.ngc`` subroutines the REMAPs
    (``M600``, ``M640``-``M644``) run."""

    default_read_only = False
    #: A user M-code program: may be created and deleted.
    MCODE_NAME = re.compile(r"^M1\d{2}$")
    #: What is listed, read and edited: those and the ``.ngc`` subroutines.
    FILE_NAME = re.compile(r"^(?:M1\d{2}|[a-z][a-z0-9_]{0,59}\.ngc)$")
    KIND = "mcode"

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    @classmethod
    def mcode_filter(cls, name: str) -> bool:
        return bool(cls.FILE_NAME.match(name))

    def __init__(self, root: Optional[Path] = None) -> None:
        super().__init__(root or paths.M_CODES_DIR)
        self.filename_filter = self.mcode_filter

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def write_file(self, filepath: str, content: str, overwrite: bool = True) -> None:
        """LinuxCNC only finds user M-code programs that are executable."""
        super().write_file(filepath, content, overwrite)
        target = self.safe_join(filepath)
        if self.MCODE_NAME.match(target.name):
            target.chmod(target.stat().st_mode | 0o111)
