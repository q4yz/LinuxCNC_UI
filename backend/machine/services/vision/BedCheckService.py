"""Empty-bed check before Z homes (UI setting ``smart.bed_check``, off by default).

Homing Z drives the nozzle and the bed together; with a print still on the
bed that is a crash. With the check on, ``HomingRoutineService`` homes X and
Y first — the head is then out of the way, always at the same place — and
asks :meth:`BedCheckService.refuse_z_homing` before anything goes towards
the bed. Z's height is unknown then; ``bed_compare`` finds the bed in the
picture by itself.

It fails safe: no camera, too dark, no picture of the empty bed or an
unclear one also refuses. The operator looks and lets the next homing pass
(:meth:`skip_next`).

Files (``data/bed_check/``): ``references.json`` and ``reference_<id>.jpg``
(the empty bed), ``picture.jpg`` (the last one taken).
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import io
import json
import logging
import os
import threading
import time
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import TYPE_CHECKING, Any

from core.atomic_json import atomic_write_json
from core.secret_file import DATA_DIR
from core.ui_settings_reader import read_ui_setting
from exceptions import BadRequestError, NotFoundError, ServiceUnavailableError
from models.BedCheckModels import (
    BedCheckHold,
    BedCheckResult,
    BedCheckState,
    BedPoint,
    BedReferenceRequest,
    BedReferenceResponse,
)
from services.machine.ConsoleLogger import LogLevel, get_console_logger

if TYPE_CHECKING:
    import numpy as np
    from services.vision.bed_compare import Reference, Result

logger = logging.getLogger("backend.vision.bed_check")

ENABLED_KEY = "smart.bed_check"
SENSITIVITY_KEY = "smart.bed_check_sensitivity"
STRICTNESS = {"low": 0.7, "normal": 1.0, "high": 1.4}
DIR_ENV = "LINUXCNC_UI_BED_CHECK_DIR"
#: Pictures are compared this wide (pixels).
WIDTH = 640
#: The machine and the camera's exposure settle first (s).
SETTLE_S = 1.0
#: Pictures per check; the middle value of each pixel counts.
FRAMES = 3
MAX_REFERENCES = 6
#: "Home anyway" is forgotten after this (s).
SKIP_VALID_S = 600.0

FrameGrabber = Callable[[], Coroutine[Any, Any, "bytes | None"]]


class BedCheckService:
    def __init__(
        self,
        folder: Path | None = None,
        grabber: FrameGrabber | None = None,
        settle_s: float = SETTLE_S,
        settings: Callable[[str, Any], Any] = read_ui_setting,
    ) -> None:
        self._folder = Path(folder or os.environ.get(DIR_ENV) or DATA_DIR / "bed_check")
        self._grabber = grabber
        self._settle_s = settle_s
        self._settings = settings
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()  # one check / picture at a time
        self._last: BedCheckResult | None = None
        self._hold: BedCheckHold | None = None
        self._skip_until = 0.0
        self._picture = int(time.time())

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    def start(self) -> None:
        """Remember the event loop the camera runs on."""
        self._loop = asyncio.get_running_loop()

    # -- state ------------------------------------------------------------- #

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    def enabled(self) -> bool:
        return self._settings(ENABLED_KEY, False) is True

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    def hold(self) -> BedCheckHold | None:
        """Set while the last homing was refused and nobody reacted."""
        return self._hold

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    def state(self) -> BedCheckState:
        return BedCheckState(enabled=self.enabled(), references=self._references(), last=self._last,
                             skip_next=self._skips())

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    def _skips(self) -> bool:
        return time.monotonic() < self._skip_until

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    def skip_next(self) -> None:
        """The operator looked: the next homing runs without the check."""
        self._skip_until = time.monotonic() + SKIP_VALID_S
        self._hold = None

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    def dismiss(self) -> None:
        self._hold = None

    # -- the empty bed ------------------------------------------------------ #

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    def _references(self) -> list[BedReferenceResponse]:
        try:
            raw = json.loads((self._folder / "references.json").read_text(encoding="utf-8"))
            return [BedReferenceResponse.model_validate(item) for item in raw["references"]]
        except FileNotFoundError:
            return []
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logger.warning("bed check: references.json is unreadable: %s", exc)
            return []

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    def _store(self, references: list[BedReferenceResponse]) -> None:
        atomic_write_json(self._folder / "references.json", {"references": [r.model_dump() for r in references]})

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    def add_reference(self, request: BedReferenceRequest) -> None:
        """Keep the picture last taken as the empty bed, with its corners."""
        from services.vision.bed_compare import order_corners

        references = self._references()
        if len(references) >= MAX_REFERENCES:
            raise BadRequestError(f"At most {MAX_REFERENCES} pictures of the empty bed; delete one first.")
        like = [(p.x, p.y) for p in references[0].corners] if references else None
        try:
            corners = order_corners([(p.x, p.y) for p in request.corners], like)
        except ValueError as exc:
            raise BadRequestError(str(exc)) from exc
        with self._lock:
            try:
                data = (self._folder / "picture.jpg").read_bytes()
            except OSError as exc:
                raise BadRequestError("Take a picture of the empty bed first.") from exc
            new_id = max((r.id for r in references), default=0) + 1
            self._write(self.reference_path(new_id), data)
            references.append(BedReferenceResponse(id=new_id, corners=[BedPoint(x=x, y=y) for x, y in corners],
                                                   hidden=request.hidden))
            self._store(references)

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    def delete_reference(self, reference_id: int) -> None:
        references = self._references()
        kept = [r for r in references if r.id != reference_id]
        if len(kept) == len(references):
            raise NotFoundError(f"Picture {reference_id}")
        self._store(kept)
        self.reference_path(reference_id).unlink(missing_ok=True)

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    def reference_path(self, reference_id: int) -> Path:
        return self._folder / f"reference_{int(reference_id)}.jpg"

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    def picture_path(self) -> Path:
        return self._folder / "picture.jpg"

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    @staticmethod
    def _write(path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(".part")
        part.write_bytes(data)
        os.replace(part, path)

    # -- pictures ----------------------------------------------------------- #

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    def _grab(self) -> bytes:
        from services.camera.TimelapseService import grab_frame

        if self._loop is None:
            raise ServiceUnavailableError("The camera is not ready.")
        coroutine = (self._grabber or grab_frame)()
        future = asyncio.run_coroutine_threadsafe(coroutine, self._loop)
        try:
            frame = future.result(timeout=15.0)
        except concurrent.futures.TimeoutError as exc:
            future.cancel()
            raise ServiceUnavailableError("The camera did not answer.") from exc
        if not frame:
            raise ServiceUnavailableError("The camera gives no picture (Settings -> Camera: default device).")
        return frame

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    @staticmethod
    def _decode(data: bytes) -> np.ndarray:
        import numpy as np
        from PIL import Image

        try:
            with Image.open(io.BytesIO(data)) as image:
                image.draft("RGB", (WIDTH, WIDTH))  # decode at a fraction of the size
                height = max(1, round(image.height * WIDTH / image.width))
                small = image.convert("RGB").resize((WIDTH, height), Image.Resampling.BOX)
        except (OSError, ValueError) as exc:
            raise ServiceUnavailableError(f"The camera's picture is damaged: {exc}") from exc
        return np.asarray(small, dtype=np.float32) / 255.0

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    def take_picture(self) -> int:
        """A new ``picture.jpg`` (to mark the empty bed in); its number."""
        with self._lock:
            time.sleep(self._settle_s)
            data = self._grab()
            self._decode(data)  # a whole picture?
            self._write(self.picture_path(), data)
            self._picture += 1
            return self._picture

    # -- the check ---------------------------------------------------------- #

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    def check(self) -> BedCheckResult:
        """Look now. Never raises for a picture it cannot judge."""
        try:
            with self._lock:
                result = self._look()
        except (ServiceUnavailableError, ImportError) as exc:
            result = BedCheckResult(clear=None, reason=str(getattr(exc, "detail", None) or exc),
                                    picture=self._picture)
        self._last = result
        return result

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    def _look(self) -> BedCheckResult:
        import numpy as np
        from services.vision.bed_compare import compare

        time.sleep(self._settle_s)
        frames = [self._grab() for _ in range(FRAMES)]
        self._write(self.picture_path(), frames[-1])
        self._picture += 1
        pictures = [self._decode(frame) for frame in frames]
        if len({p.shape for p in pictures}) != 1:
            raise ServiceUnavailableError("The camera changed its picture size.")
        strictness = STRICTNESS.get(str(self._settings(SENSITIVITY_KEY, "normal")), 1.0)
        found: Result = compare(np.median(np.stack(pictures), axis=0), self._load(), strictness=strictness)
        return BedCheckResult(
            clear=found.clear, reason=found.reason, size_percent=round(found.size_percent, 2),
            outline=self._points(found.outline), patch=self._points(found.patch), picture=self._picture,
        )

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    @staticmethod
    def _points(points: tuple[tuple[float, float], ...]) -> list[BedPoint]:
        # construct: an outline may leave the picture further than an operator can click
        return [BedPoint.model_construct(x=round(x, 4), y=round(y, 4)) for x, y in points]

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    def _load(self) -> list[Reference]:
        from services.vision.bed_compare import Reference

        out = []
        for ref in self._references():
            try:
                image = self._decode(self.reference_path(ref.id).read_bytes())
            except (OSError, ServiceUnavailableError) as exc:
                logger.warning("bed check: picture %d of the empty bed is unreadable: %s", ref.id, exc)
                continue
            a, b, c, d = ((p.x, p.y) for p in ref.corners)
            hidden = (ref.hidden.x0, ref.hidden.y0, ref.hidden.x1, ref.hidden.y1) if ref.hidden else None
            out.append(Reference(image, (a, b, c, d), hidden))
        return out

    # @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
    def refuse_z_homing(self) -> str | None:
        """Called on the homing worker with X and Y homed: why Z must not
        home now, or ``None``. "Home anyway" is used up here."""
        console = get_console_logger()
        if self._skips():
            self._skip_until = 0.0
            self._hold = None
            console.log_event("Bed check skipped (home anyway).", level=LogLevel.WARNING, source="CMD")
            return None
        result = self.check()
        if result.clear:
            self._hold = None
            console.log_event("Bed check: the bed is empty.", level=LogLevel.INFO, source="CMD")
            return None
        self._hold = BedCheckHold(reason=result.reason, picture=result.picture)
        return f"bed check: {result.reason}. Z was not homed."


_service: BedCheckService | None = None


# @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
def get_bed_check_service() -> BedCheckService:
    global _service
    if _service is None:
        _service = BedCheckService()
    return _service


__all__ = ["BedCheckService", "get_bed_check_service"]
