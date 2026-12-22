"""PrintGuard's "Light" model (a small MobileNetV4) on onnxruntime.

The model is AGPL-3.0-only (or a commercial licence from its author), this
repository is MIT: the model is not part of it. It is downloaded, with its
licence, to the machine whose operator switches the detection on.
onnxruntime (MIT) goes into the detector's folder, not the backend's venv.
"""
from __future__ import annotations

import hashlib
import io
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from services.vision.detectors.base import DetectorError, FailureDetector

if TYPE_CHECKING:
    import numpy as np

_COMMIT = "f7dd456c82339549a518c0ea171fedeec3602a87"  # PrintGuard v3.1.1
_BASE = f"https://raw.githubusercontent.com/oliverbravery/PrintGuard/{_COMMIT}/models"
#: name -> (URL, SHA-256)
_FILES = {
    "AGPL-3.0.txt": (f"{_BASE}/AGPL-3.0.txt", "0d96a4ff68ad6d4b6f1f30f713b18d5184912ba8dd389f86aa7710db079abcb0"),
    "LICENSE.md": (f"{_BASE}/LICENSE.md", "d3e0d8ae88b7599dcbb49aafdd687ff6a9200708f9b4dbb7687d1e575bdf6e74"),
    "model.onnx": (f"{_BASE}/light/model.onnx", "068811f1e929406669c514fe4793c54f816ba6eaafb3f082185d463bab893a42"),
}
_RUNTIME = "onnxruntime>=1.17,<2"

# The model's metadata.json
_SHORT_EDGE = 293
_SIZE = 256
_MEAN = (0.485, 0.456, 0.406)
_STD = (0.229, 0.224, 0.225)
#: A wide picture is looked at in squares that overlap by this part, at most so many.
_OVERLAP = 0.2
_MAX_SQUARES = 4


# @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
def squares(width: int, height: int) -> list[tuple[int, int, int, int]]:
    """The squares (left, top, right, bottom) that cover the picture along
    its long side: the model only knows squares."""
    side, long = min(width, height), max(width, height)
    ratio = long / side
    count = 1 if ratio <= 1 + _OVERLAP else min(_MAX_SQUARES, math.ceil((ratio - _OVERLAP) / (1 - _OVERLAP)))
    starts = [round((long - side) * (k / (count - 1) if count > 1 else 0.5)) for k in range(count)]
    return [(s, 0, s + side, side) if width >= height else (0, s, side, s + side) for s in starts]


class PrintGuardLight(FailureDetector):
    id = "printguard_light"
    name = "PrintGuard Light"
    license = "AGPL-3.0-only"
    source = "https://github.com/oliverbravery/PrintGuard"
    #: PrintGuard itself alerts from 0.75
    thresholds = {"low": 0.88, "normal": 0.75, "high": 0.6}

    def __init__(self, folder: Path) -> None:
        super().__init__(folder)
        self._runtime = folder / "runtime"
        self._session: Any = None

    # -- install ------------------------------------------------------------ #

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    def installed(self) -> bool:
        return all((self.folder / name).is_file() for name in _FILES) and (self._runtime / "onnxruntime").is_dir()

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    def install(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        for name, (url, digest) in _FILES.items():
            if not (self.folder / name).is_file():
                self._download(name, url, digest)
        if not (self._runtime / "onnxruntime").is_dir():
            self._install_runtime()

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    def _download(self, name: str, url: str, digest: str) -> None:
        import httpx

        try:
            answer = httpx.get(url, timeout=60.0, follow_redirects=True)
            answer.raise_for_status()
        except httpx.HTTPError as exc:
            raise DetectorError(f"cannot download {name}: {exc}") from exc
        if hashlib.sha256(answer.content).hexdigest() != digest:
            raise DetectorError(f"{name} was damaged on the way (wrong checksum)")
        part = self.folder / f"{name}.part"
        part.write_bytes(answer.content)
        os.replace(part, self.folder / name)

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    def _install_runtime(self) -> None:
        """onnxruntime alone: to run a model it needs only numpy, which the backend has."""
        part = self.folder / "runtime.part"
        shutil.rmtree(part, ignore_errors=True)
        shutil.rmtree(self._runtime, ignore_errors=True)
        try:
            done = subprocess.run(
                [sys.executable, "-m", "pip", "install", "--no-deps", "--no-cache-dir", "--no-compile",
                 "--only-binary=:all:", "--disable-pip-version-check", "--target", str(part), _RUNTIME],
                capture_output=True, text=True, timeout=1200, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DetectorError(f"cannot install onnxruntime: {exc}") from exc
        if done.returncode != 0:
            shutil.rmtree(part, ignore_errors=True)
            lines = done.stderr.strip().splitlines() or ["pip failed"]
            raise DetectorError(f"cannot install onnxruntime: {lines[-1]}")
        os.replace(part, self._runtime)

    # -- looking ------------------------------------------------------------ #

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    def load(self) -> None:
        sys.path.append(str(self._runtime))  # behind the backend's own packages: its numpy counts
        try:
            import onnxruntime as ort  # type: ignore[import-not-found, import-untyped, unused-ignore]

            options = ort.SessionOptions()
            options.intra_op_num_threads = options.inter_op_num_threads = 1  # the other cores are LinuxCNC's
            options.enable_cpu_mem_arena = False
            self._session = ort.InferenceSession(str(self.folder / "model.onnx"), options,
                                                 providers=["CPUExecutionProvider"])
        except Exception as exc:  # noqa: BLE001 - onnxruntime raises its own classes
            raise DetectorError(f"the model does not load: {exc}") from exc

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    def score(self, jpeg: bytes) -> float:
        """The worst square's probability of a failed print."""
        worst = 0.0
        for tensor in self._tensors(jpeg):
            value = float(self._session.run(None, {self._session.get_inputs()[0].name: tensor})[0][0])
            if not math.isfinite(value):
                raise DetectorError("the model gave no number")
            worst = max(worst, value)
        return worst

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    @staticmethod
    def _tensors(jpeg: bytes) -> list[np.ndarray]:
        import numpy as np
        from PIL import Image

        out = []
        try:
            with Image.open(io.BytesIO(jpeg)) as image:
                image.draft("RGB", (_SHORT_EDGE, _SHORT_EDGE))  # decode at a fraction of the size
                rgb = image.convert("RGB")
        except (OSError, ValueError) as exc:
            raise DetectorError(f"the camera's picture is damaged: {exc}") from exc
        edge = (_SHORT_EDGE - _SIZE) // 2
        for box in squares(rgb.width, rgb.height):
            square = rgb.resize((_SHORT_EDGE, _SHORT_EDGE), Image.Resampling.BILINEAR, box=box)
            pixels = np.asarray(square.crop((edge, edge, edge + _SIZE, edge + _SIZE)), dtype=np.float32) / 255.0
            pixels = (pixels - np.array(_MEAN, np.float32)) / np.array(_STD, np.float32)
            out.append(pixels.transpose(2, 0, 1)[np.newaxis])
        return out


__all__ = ["PrintGuardLight", "squares"]
