import logging
import os
import uuid
from pathlib import Path
from typing import BinaryIO, Optional

from . import paths
from .FileService import FileService

logger = logging.getLogger("backend.services.machine_model_file_service")


class MachineModelFileService(FileService):
    """The 3D models of the machine's own parts (frame, bed, head) the 3D
    viewer shows, in ``backend/data/machine_models/``.

    A model is stored under a new random name and never changed after that:
    the part's name lives in the UI setting ``viewer.machine_parts``, and a
    browser may keep the file for ever.
    """

    default_read_only = False
    #: What the viewer's loaders read (``frontend/src/helpers/modelLoader.ts``).
    ALLOWED_EXTENSIONS = (".stl", ".obj", ".3mf")
    MAX_BYTES = 50 * 1024 * 1024
    _CHUNK = 1024 * 1024

    def __init__(self, root: Optional[Path] = None) -> None:
        super().__init__(root or paths.MACHINE_MODELS_DIR)
        self.filename_filter = self.model_filter

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    @classmethod
    def model_filter(cls, name: str) -> bool:
        return name.lower().endswith(cls.ALLOWED_EXTENSIONS)

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def save_model(self, filename: str, source: BinaryIO) -> str:
        """Store an upload; returns the stored file's name. ``ValueError``:
        another format, empty or too large."""
        extension = Path(filename.replace("\\", "/")).suffix.lower()
        if extension not in self.ALLOWED_EXTENSIONS:
            raise ValueError(f"A model must be one of {', '.join(self.ALLOWED_EXTENSIONS)}.")
        name = f"{uuid.uuid4().hex}{extension}"
        # not a listed extension while it is incomplete
        partial = self.safe_join(f"{name}.part")
        try:
            size = 0
            with partial.open("wb") as out:
                while chunk := source.read(self._CHUNK):
                    size += len(chunk)
                    if size > self.MAX_BYTES:
                        raise ValueError(f"The model is larger than {self.MAX_BYTES // 1024 // 1024} MB. "
                                         "Export it with fewer triangles.")
                    out.write(chunk)
            if size == 0:
                raise ValueError("The file is empty.")
            os.replace(partial, self.safe_join(name))
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
        logger.info("Stored machine model %s (%s, %d bytes)", name, filename, size)
        return name

    # @intent:INT-0044 Every file root goes through one FileService with per-root policy
    def model_path(self, name: str) -> Path:
        """The stored model ``name``. ``FileNotFoundError`` when there is none."""
        path = self.safe_join(name)
        if path.parent != self.root.resolve() or not self.model_filter(path.name) or not path.is_file():
            raise FileNotFoundError(name)
        return path


__all__ = ["MachineModelFileService"]
