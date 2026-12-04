"""Timelapse: one camera frame per layer of a print, then a video.

On (UI setting ``timelapse.enabled``), every job the
:class:`~services.program.JobTracker.JobTracker` runs is recorded:

* the layers are the slicer's layer-change comments, which the converter
  keeps in the ``.ngc`` (``;LAYER_CHANGE``, ``; CHANGE_LAYER``,
  ``;LAYER:<n>``); a frame is taken when motion reaches each one. A file
  without them gets a frame every :attr:`TimelapseService.INTERVAL_S`;
* a frame is one JPEG cut from the default camera's MJPEG stream (the
  same fan-out the browser's live view uses);
* when the job ends, ``ffmpeg`` (when installed) renders ``timelapse.mp4``
  at :attr:`TimelapseService.FPS`. Without it the frames still play in
  the browser.

Each print is a folder in ``data/timelapse/<id>/``: ``frame_00001.jpg``...,
``meta.json`` and ``timelapse.mp4``.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

from services.program.JobTracker import Job, get_job_tracker

logger = logging.getLogger("backend.services.camera.TimelapseService")

SETTING_ENABLED = "timelapse.enabled"
VIDEO_NAME = "timelapse.mp4"
META_NAME = "meta.json"
_LAYER = re.compile(r"^\s*;\s*(?:LAYER_CHANGE|CHANGE_LAYER|LAYER:\s*-?\d+)\s*$", re.IGNORECASE)
_ID = re.compile(r"^[A-Za-z0-9_.-]+$")
_SOI, _EOI = b"\xff\xd8", b"\xff\xd9"

FrameGrabber = Callable[[], Awaitable[Optional[bytes]]]


def layer_lines(path: Optional[str]) -> List[int]:
    """The 1-based line numbers of the file's layer changes."""
    if not path:
        return []
    lines: List[int] = []
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fp:
            for number, line in enumerate(fp, start=1):
                if line.lstrip().startswith(";") and _LAYER.match(line):
                    lines.append(number)
    except OSError:
        return []
    return lines


def cut_jpeg(buffer: bytes) -> Optional[bytes]:
    """The first whole JPEG in an MJPEG byte stream, else ``None``."""
    start = buffer.find(_SOI)
    if start < 0:
        return None
    end = buffer.find(_EOI, start + 2)
    if end < 0:
        return None
    return buffer[start:end + 2]


async def grab_frame(timeout: float = 4.0) -> Optional[bytes]:
    """One JPEG from the default camera, ``None`` when there is none."""
    from routers import camera as camera_router
    from services.camera.SharedMjpegProxy import MjpegFanout

    camera_id = camera_router._supervisor.read_default_device_id()
    try:
        _, iterator, sub, fanout_url = await camera_router._subscribe_camera(camera_id)
    except Exception as exc:  # noqa: BLE001 - no camera: no frame
        logger.debug("timelapse: no camera (%s)", exc)
        return None
    buffer = b""
    try:
        async def read() -> Optional[bytes]:
            nonlocal buffer
            async for chunk in iterator:
                buffer += chunk
                frame = cut_jpeg(buffer)
                if frame is not None:
                    return frame
                if len(buffer) > 8_000_000:
                    buffer = buffer[-4_000_000:]
            return None

        return await asyncio.wait_for(read(), timeout)
    except (asyncio.TimeoutError, Exception) as exc:  # noqa: BLE001
        logger.debug("timelapse: frame failed (%s)", exc)
        return None
    finally:
        MjpegFanout.release(fanout_url, sub)


@dataclass
class _Recording:
    job: Job
    folder: Path
    layers: List[int]
    next_layer: int = 0
    frames: int = 0
    last_frame_at: float = 0.0
    meta: Dict[str, Any] = field(default_factory=dict)


def _safe_stem(file: str) -> str:
    stem = Path(file).stem or "print"
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", stem)[:60]


class TimelapseService:
    POLL_S = 0.5
    #: A file without layer comments: a frame this often (s).
    INTERVAL_S = 10.0
    FPS = 30

    def __init__(self, root: Path, grabber: FrameGrabber = grab_frame,
                 enabled: Optional[Callable[[], bool]] = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.root = Path(root)
        self._grab = grabber
        self._enabled = enabled or self._setting_enabled
        self._clock = clock
        self._rec: Optional[_Recording] = None
        self._task: Optional["asyncio.Task[None]"] = None
        self._renders: set["asyncio.Task[None]"] = set()

    @staticmethod
    def _setting_enabled() -> bool:
        from core.ui_settings_reader import read_ui_setting

        return bool(read_ui_setting(SETTING_ENABLED, False))

    # -- the loop ---------------------------------------------------------

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    async def _run(self) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - the loop keeps going
                logger.exception("timelapse tick failed")
            await asyncio.sleep(self.POLL_S)

    async def tick(self) -> None:
        job = get_job_tracker().current()
        rec = self._rec
        if rec is not None and job is not rec.job:
            await self._finish(rec)
            rec = self._rec = None
        if rec is None and job is not None:
            try:
                enabled = self._enabled()
            except Exception as exc:  # noqa: BLE001
                logger.debug("TimelapseService: failed to read enabled setting: %s", exc)
                enabled = False
            if enabled:
                rec = self._rec = self._begin(job)
        if rec is not None:
            await self._maybe_capture(rec)

    # -- one recording ----------------------------------------------------

    def _begin(self, job: Job) -> _Recording:
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(job.started_at))
        folder = self.root / f"{stamp}-{_safe_stem(job.file)}"
        folder.mkdir(parents=True, exist_ok=True)
        rec = _Recording(job=job, folder=folder, layers=layer_lines(job.path))
        rec.meta = {"id": folder.name, "file": job.file, "started_at": job.started_at, "ended_at": None,
                    "frames": 0, "layers": len(rec.layers), "fps": self.FPS, "video": False, "recording": True}
        self._write_meta(rec)
        logger.info("timelapse: recording %s (%d layers)", job.file, len(rec.layers))
        return rec

    async def _maybe_capture(self, rec: _Recording) -> None:
        now = self._clock()
        if rec.layers:
            line = rec.job.max_line
            if rec.next_layer >= len(rec.layers) or line < rec.layers[rec.next_layer]:
                return
            while rec.next_layer < len(rec.layers) and line >= rec.layers[rec.next_layer]:
                rec.next_layer += 1
        elif rec.frames and now - rec.last_frame_at < self.INTERVAL_S:
            return
        rec.last_frame_at = now
        frame = await self._grab()
        if frame is None:
            return
        rec.frames += 1
        (rec.folder / f"frame_{rec.frames:05d}.jpg").write_bytes(frame)
        rec.meta["frames"] = rec.frames
        self._write_meta(rec)

    async def _finish(self, rec: _Recording) -> None:
        # the finished part: one last frame
        frame = await self._grab()
        if frame is not None:
            rec.frames += 1
            (rec.folder / f"frame_{rec.frames:05d}.jpg").write_bytes(frame)
        if rec.frames == 0:
            shutil.rmtree(rec.folder, ignore_errors=True)
            logger.info("timelapse: no frames for %s (no camera?)", rec.job.file)
            return
        rec.meta.update(frames=rec.frames, ended_at=self._clock(), recording=False)
        self._write_meta(rec)
        if rec.frames >= 2 and shutil.which("ffmpeg"):
            task = asyncio.create_task(self._render(rec.folder))
            self._renders.add(task)
            task.add_done_callback(self._renders.discard)

    async def _render(self, folder: Path) -> None:
        out = folder / VIDEO_NAME
        common = ["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(self.FPS),
                  "-i", str(folder / "frame_%05d.jpg"), "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2"]
        for codec in (["-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart"],
                      ["-c:v", "mpeg4", "-q:v", "3"]):
            proc = await asyncio.create_subprocess_exec(
                *common, *codec, str(out), stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
            _, err = await proc.communicate()
            if proc.returncode == 0 and out.exists():
                self._update_meta(folder, video=True)
                logger.info("timelapse: rendered %s", out)
                return
            logger.warning("timelapse: ffmpeg %s failed: %s", codec[1], err.decode(errors="ignore")[-300:])

    # -- storage ------------------------------------------------------------

    @staticmethod
    def _write_meta(rec: _Recording) -> None:
        (rec.folder / META_NAME).write_text(json.dumps(rec.meta), encoding="utf-8")

    def _update_meta(self, folder: Path, **changes: Any) -> None:
        meta = self._read_meta(folder)
        if meta is not None:
            meta.update(changes)
            (folder / META_NAME).write_text(json.dumps(meta), encoding="utf-8")

    @staticmethod
    def _read_meta(folder: Path) -> Optional[Dict[str, Any]]:
        try:
            meta = json.loads((folder / META_NAME).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        meta["id"] = folder.name
        meta["video"] = (folder / VIDEO_NAME).exists()
        return meta

    def folder(self, timelapse_id: str) -> Optional[Path]:
        if not _ID.match(timelapse_id):
            return None
        folder = self.root / timelapse_id
        return folder if folder.is_dir() else None

    def list(self) -> List[Dict[str, Any]]:
        if not self.root.is_dir():
            return []
        items = [meta for folder in self.root.iterdir() if folder.is_dir()
                 for meta in [self._read_meta(folder)] if meta is not None]
        items.sort(key=lambda m: m.get("started_at") or 0, reverse=True)
        return items

    def frame(self, timelapse_id: str, index: int) -> Optional[Path]:
        folder = self.folder(timelapse_id)
        if folder is None or index < 1:
            return None
        path = folder / f"frame_{index:05d}.jpg"
        return path if path.is_file() else None

    def video(self, timelapse_id: str) -> Optional[Path]:
        folder = self.folder(timelapse_id)
        path = folder / VIDEO_NAME if folder is not None else None
        return path if path is not None and path.is_file() else None

    def delete(self, timelapse_id: str) -> bool:
        folder = self.folder(timelapse_id)
        if folder is None:
            return False
        if self._rec is not None and self._rec.folder == folder:
            return False  # still recording
        shutil.rmtree(folder, ignore_errors=True)
        return True

    @staticmethod
    def ffmpeg_available() -> bool:
        return shutil.which("ffmpeg") is not None


_service: Optional[TimelapseService] = None


def get_timelapse_service() -> TimelapseService:
    global _service
    if _service is None:
        from domain_file_services import paths

        _service = TimelapseService(paths.TIMELAPSE_DIR)
    return _service


__all__ = ["TimelapseService", "cut_jpeg", "get_timelapse_service", "layer_lines"]
