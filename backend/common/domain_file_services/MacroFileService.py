from typing import Optional
from pathlib import Path
from .FileService import FileService
from . import paths

class MacroFileService(FileService):
    """Manages the macros: .ngc subroutines and .py macros."""

    default_read_only = False
    ALLOWED_EXTENSIONS = (".ngc", ".py")

    # @intent:INT-0131 Manages the macros: .ngc subroutines and .py macros
    @classmethod
    def macro_filter(cls, name: str) -> bool:
        return name.lower().endswith(cls.ALLOWED_EXTENSIONS)

    def __init__(self, root: Optional[Path] = None) -> None:
        super().__init__(root or paths.MACROS_DIR)
        self.filename_filter = self.macro_filter