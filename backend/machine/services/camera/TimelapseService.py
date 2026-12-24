"""Timelapse: camera frames of every print, then a video.

On (UI setting ``timelapse.enabled``, on unless switched off), every job
the :class:`~services.program.JobTracker.JobTracker` runs is recorded. A
frame is taken:

* **slicer** — at the slicer's own timelapse frames, when the file has
  them (``TIMELAPSE_TAKE_FRAME``, ``M240``, Bambu's ``M971 S11``): the
  converter turned each into a short dwell marked ``[timelapse frame]``
  and the frame is taken while the head stands there (its layer-change
  G-code put it where the slicer wants it);
* **layer** — else at every layer change (``;LAYER_CHANGE``,
  ``; CHANGE_LAYER``, ``;LAYER:<n>``, kept by the converter), without
  moving the head;
* **interval** — a file without either: every :attr:`INTERVAL_S`;

plus one last frame of the finished part. A frame is one JPEG cut from
the default camera's MJPEG stream (the fan-out the browser's live view
uses); ``ffmpeg`` (when installed) renders ``timelapse.mp4`` at
:attr:`FPS` once the print ended.

The last :attr:`RECENT` prints' timelapses are kept on their own: a new
print drops the oldest. A **saved** one is kept until it is deleted.

Each print is a folder in ``data/timelapse/<id>/``: ``frame_00001.jpg``...,
``meta.json`` and ``timelapse.mp4``.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

from services.program.JobTracker import Job, get_job_tracker

logger = logging.getLogger("backend.services.camera.TimelapseService")

SETTING_ENABLED = "timelapse.enabled"
SETTING_CAMERA_PREFERENCES = "camera.preferences"
VIDEO_NAME = "timelapse.mp4"
META_NAME = "meta.json"
_ROTATE_VALUES = frozenset({0, 90, 180, 270})
_ROTATE_VF: Dict[int, tuple[str, ...]] = {
    0: (),
    90: ("transpose=1",),
    180: ("hflip", "vflip"),
    270: ("transpose=2",),
}
_LAYER = re.compile(r"^\s*;\s*(?:LAYER_CHANGE|CHANGE_LAYER|LAYER:\s*-?\d+)\s*$", re.IGNORECASE)
#: a slicer timelapse frame in a converted file: the converter's marked
#: dwell, a macro call of that name, or (a file converted before) the
#: commented-out command
_SLICER_FRAME = re.compile(
    r"\[timelapse frame\]|o<timelapse_take_frame>|^\s*;\s*(?:TIMELAPSE_TAKE_FRAME|M0*240(?![0-9.])|M0*971\s+S11)",
    re.IGNORECASE)
_MOTION = re.compile(r"^\s*(?:N\d+\s*)?(?:G0*[0-3](?![0-9.])|[XYZIJK]\s*[-+.\d])", re.IGNORECASE)
_ID = re.compile(r"^[A-Za-z0-9_.-]+$")
_SOI, _EOI = b"\xff\xd8", b"\xff\xd9"

FrameGrabber = Callable[[], Awaitable[Optional[bytes]]]

#: the camera :func:`grab_frame` took its last frame from
_last_camera_id: Optional[str] = None


# @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
def camera_orientation(camera_id: Optional[str] = None) -> tuple[int, bool]:
    """Read ``(rotate, mirror)`` for the timelapse camera from ``camera.preferences``
    so rendered timelapses match the live CameraViewer orientation: the
    camera the last frame came from, before one the first that would be
    tried. A camera without a stored row is upright."""
    from core.ui_settings_reader import read_ui_setting

    prefs = read_ui_setting(SETTING_CAMERA_PREFERENCES, {})
    if not isinstance(prefs, dict):
        return (0, False)
    cid = camera_id or _last_camera_id or next(iter(_candidate_camera_ids()), None)
    row = prefs.get(cid) if cid else None
    if not isinstance(row, dict):
        return (0, False)
    raw_rot = row.get("rotate", 0)
    rotate = int(raw_rot) if isinstance(raw_rot, (int, float)) and int(raw_rot) in _ROTATE_VALUES else 0
    return (rotate, row.get("mirror") is True)


# @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
def video_filter(rotate: int = 0, mirror: bool = False) -> str:
    """Build the ffmpeg ``-vf`` chain matching CameraViewer's CSS
    ``rotate(Rdeg) scaleX(-1)`` (mirror first, then clockwise rotation, then even dimensions)."""
    filters: List[str] = []
    if mirror:
        filters.append("hflip")
    rot = rotate if rotate in _ROTATE_VALUES else 0
    filters.extend(_ROTATE_VF[rot])
    filters.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
    return ",".join(filters)


# @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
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


@dataclass(frozen=True)
class FramePoint:
    """A slicer timelapse frame: its line, and ``arm``, the last motion
    line before it — the move that brings the head where the frame is."""
    line: int
    arm: int


# @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
def slicer_frames(path: Optional[str]) -> List[FramePoint]:
    """The file's slicer timelapse frames (1-based lines); several with no
    move between them are one."""
    if not path:
        return []
    points: List[FramePoint] = []
    last_motion = 0
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fp:
            for number, line in enumerate(fp, start=1):
                if _SLICER_FRAME.search(line):
                    if not points or points[-1].arm != last_motion:
                        points.append(FramePoint(number, last_motion))
                elif _MOTION.match(line):
                    last_motion = number
    except OSError:
        return []
    return points


# @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
def cut_jpeg(buffer: bytes) -> Optional[bytes]:
    """The first whole JPEG in an MJPEG byte stream, else ``None``."""
    start = buffer.find(_SOI)
    if start < 0:
        return None
    end = buffer.find(_EOI, start + 2)
    if end < 0:
        return None
    return buffer[start:end + 2]


# @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
def _candidate_camera_ids() -> List[str]:
    """Camera IDs to try for timelapse capture: the configured default first,
    then any detected USB camera, then any configured IP camera URL (mirrors
    how the frontend CameraViewer picks the first available camera when
    ``camera.default_device_id`` has not been saved explicitly)."""
    from routers import camera as camera_router
    from services.camera.camera_detection import detect_usb_cameras

    candidates: List[str] = []
    default_id = camera_router._supervisor.read_default_device_id()
    if default_id:
        candidates.append(default_id)
    try:
        for dev in detect_usb_cameras():
            if dev.id and dev.id not in candidates:
                candidates.append(dev.id)
    except Exception as exc:  # noqa: BLE001 - best-effort detection
        logger.debug("timelapse: USB camera scan failed (%s)", exc)
    ip_url = camera_router._supervisor.read_ip_camera_url()
    if ip_url and ip_url not in candidates:
        candidates.append(ip_url)
    return candidates


# @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
async def grab_frame(timeout: float = 4.0) -> Optional[bytes]:
    """One JPEG from the default (or first available) camera, ``None`` when
    there is none."""
    from routers import camera as camera_router
    from services.camera.SharedMjpegProxy import MjpegFanout

    candidates = _candidate_camera_ids()
    if not candidates:
        logger.warning("timelapse: no camera found (set a default camera or connect a USB / IP camera)")
        return None
    iterator = sub = fanout_url = None
    last_error: Optional[Exception] = None
    for camera_id in candidates:
        try:
            _, iterator, sub, fanout_url = await camera_router._subscribe_camera(camera_id)
            break
        except Exception as exc:  # noqa: BLE001 - try next available camera
            last_error = exc
            logger.debug("timelapse: camera %s unavailable (%s)", camera_id, exc)
    if iterator is None or sub is None or fanout_url is None:
        logger.warning("timelapse: could not open any camera (%s)", last_error)
        return None
    buffer = b""
    try:
        # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
        async def read() -> Optional[bytes]:
            nonlocal buffer
            global _last_camera_id
            async for chunk in iterator:
                buffer += chunk
                frame = cut_jpeg(buffer)
                if frame is not None:
                    _last_camera_id = camera_id
                    return frame
                if len(buffer) > 8_000_000:
                    buffer = buffer[-4_000_000:]
            return None

        return await asyncio.wait_for(read(), timeout)
    except (asyncio.TimeoutError, Exception) as exc:  # noqa: BLE001
        logger.warning("timelapse: frame capture failed (%s)", exc)
        return None
    finally:
        MjpegFanout.release(fanout_url, sub)


@dataclass
class _Recording:
    job: Job
    folder: Path
    layers: List[int]
    points: List[FramePoint] = field(default_factory=list)
    next_layer: int = 0
    next_point: int = 0
    rest_since: Optional[float] = None  # the head at rest at the next point's arm
    frames: int = 0
    last_frame_at: float = 0.0
    meta: Dict[str, Any] = field(default_factory=dict)

    # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
    @property
    def mode(self) -> str:
        return "slicer" if self.points else "layer" if self.layers else "interval"


# @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
def _safe_stem(file: str) -> str:
    stem = Path(file).stem or "print"
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", stem)[:60]


class TimelapseService:
    POLL_S = 0.2
    #: A file without layer comments: a frame this often (s).
    INTERVAL_S = 30.0
    FPS = 30
    #: The last prints kept without being saved.
    RECENT = 3
    #: Slicer frames: the head counts as standing (units/s) ...
    REST_VELOCITY = 0.5
    #: ... once it stood this long (s); the dwell is 1 s.
    REST_S = 0.15

    def __init__(self, root: Path, grabber: FrameGrabber = grab_frame,
                 enabled: Optional[Callable[[], bool]] = None,
                 clock: Callable[[], float] = time.time,
                 orientation: Optional[Callable[[], tuple[int, bool]]] = None) -> None:
        self.root = Path(root)
        self._grab = grabber
        self._enabled = enabled or self._setting_enabled
        self._clock = clock
        self._orientation = orientation or camera_orientation
        self._rec: Optional[_Recording] = None
        self._task: Optional["asyncio.Task[None]"] = None
        self._renders: set["asyncio.Task[None]"] = set()

    # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
    @staticmethod
    def _setting_enabled() -> bool:
        from core.ui_settings_reader import read_ui_setting

        return bool(read_ui_setting(SETTING_ENABLED, True))

    # -- the loop ---------------------------------------------------------

    # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
    async def _run(self) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - the loop keeps going
                logger.exception("timelapse tick failed")
            await asyncio.sleep(self.POLL_S)

    # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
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

    # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
    def _begin(self, job: Job) -> _Recording:
        self._drop_old_recent()
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(job.started_at))
        folder = self.root / f"{stamp}-{_safe_stem(job.file)}"
        folder.mkdir(parents=True, exist_ok=True)
        rec = _Recording(job=job, folder=folder, layers=layer_lines(job.path), points=slicer_frames(job.path))
        rec.meta = {"id": folder.name, "file": job.file, "started_at": job.started_at, "ended_at": None,
                    "frames": 0, "layers": len(rec.layers), "fps": self.FPS, "video": False, "recording": True,
                    "saved": False, "mode": rec.mode, "rotate": 0, "mirror": False}
        self._read_orientation(rec)
        self._write_meta(rec)
        logger.info("timelapse: recording %s (%s: %d layers, %d slicer frames)",
                    job.file, rec.mode, len(rec.layers), len(rec.points))
        return rec

    # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
    def _read_orientation(self, rec: _Recording) -> None:
        """The recording camera's setting now: read with every frame, so the
        camera really used counts, and a change during the print."""
        try:
            rotate, mirror = self._orientation()
        except Exception as exc:  # noqa: BLE001
            logger.debug("TimelapseService: failed to read camera orientation: %s", exc)
            return
        rec.meta.update(rotate=rotate, mirror=mirror)

    # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
    def _drop_old_recent(self) -> None:
        """Room for the new print: the unsaved timelapses beyond the newest
        RECENT - 1 go."""
        recent = [m for m in self.list() if not m.get("saved") and not m.get("recording")]
        for meta in recent[self.RECENT - 1:]:
            folder = self.folder(str(meta["id"]))
            if folder is not None:
                shutil.rmtree(folder, ignore_errors=True)
                logger.info("timelapse: dropped %s (more than %d recent)", meta["id"], self.RECENT)

    # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
    def _due(self, rec: _Recording, now: float) -> bool:
        """A frame now? Advances past the layer / slicer frame it takes."""
        job = rec.job
        if rec.points:
            if rec.next_point >= len(rec.points):
                return False
            point = rec.points[rec.next_point]
            if job.max_line > point.line:
                due = True  # already past it (a short dwell between two polls)
            elif job.motion_line >= point.arm and job.velocity <= self.REST_VELOCITY:
                if rec.rest_since is None:
                    rec.rest_since = now
                due = now - rec.rest_since >= self.REST_S
            else:
                rec.rest_since = None
                due = False
            if due:
                # this one, and any the head ran past meanwhile: one frame
                rec.rest_since = None
                rec.next_point += 1
                while rec.next_point < len(rec.points) and job.max_line > rec.points[rec.next_point].line:
                    rec.next_point += 1
            return due
        if rec.layers:
            line = job.max_line
            if rec.next_layer >= len(rec.layers) or line < rec.layers[rec.next_layer]:
                return False
            while rec.next_layer < len(rec.layers) and line >= rec.layers[rec.next_layer]:
                rec.next_layer += 1
            return True
        return not rec.frames or now - rec.last_frame_at >= self.INTERVAL_S

    # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
    async def _maybe_capture(self, rec: _Recording) -> None:
        now = self._clock()
        if not self._due(rec, now):
            return
        rec.last_frame_at = now
        frame = await self._grab()
        if frame is None:
            return
        rec.frames += 1
        (rec.folder / f"frame_{rec.frames:05d}.jpg").write_bytes(frame)
        rec.meta["frames"] = rec.frames
        self._read_orientation(rec)
        self._write_meta(rec)

    # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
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
        self._read_orientation(rec)
        rec.meta.update(frames=rec.frames, ended_at=self._clock(), recording=False)
        self._write_meta(rec)
        if rec.frames >= 2 and shutil.which("ffmpeg"):
            task = asyncio.create_task(self._render(rec.folder))
            self._renders.add(task)
            task.add_done_callback(self._renders.discard)

    # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
    @staticmethod
    def _deprioritise_render_child() -> None:
        """Lower CPU priority and raise OOM score in the ffmpeg child so a
        1 GB board kills the render rather than LinuxCNC."""
        try:
            os.nice(15)
        except OSError:
            pass
        try:
            with open("/proc/self/oom_score_adj", "wb") as fp:
                fp.write(b"500")
        except OSError:
            pass

    # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
    async def _render(self, folder: Path) -> None:
        out = folder / VIDEO_NAME
        meta = self._read_meta(folder) or {}
        vf = video_filter(int(meta.get("rotate") or 0), bool(meta.get("mirror")))
        common = ["ffmpeg", "-y", "-loglevel", "error", "-threads", "1", "-framerate", str(self.FPS),
                  "-i", str(folder / "frame_%05d.jpg"), "-vf", vf]
        spawn_kwargs: Dict[str, Any] = {}
        if sys.platform != "win32":
            spawn_kwargs["preexec_fn"] = self._deprioritise_render_child
        for codec in (["-c:v", "libx264", "-preset", "veryfast", "-threads", "1",
                       "-pix_fmt", "yuv420p", "-movflags", "+faststart"],
                      ["-c:v", "mpeg4", "-threads", "1", "-q:v", "3"]):
            proc = await asyncio.create_subprocess_exec(
                *common, *codec, str(out),
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE, **spawn_kwargs)
            _, err = await proc.communicate()
            if proc.returncode == 0 and out.exists():
                self._update_meta(folder, video=True)
                logger.info("timelapse: rendered %s", out)
                return
            logger.warning("timelapse: ffmpeg %s failed: %s", codec[1], err.decode(errors="ignore")[-300:])

    # -- storage ------------------------------------------------------------

    # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
    @staticmethod
    def _write_meta(rec: _Recording) -> None:
        (rec.folder / META_NAME).write_text(json.dumps(rec.meta), encoding="utf-8")

    # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
    def _update_meta(self, folder: Path, **changes: Any) -> None:
        meta = self._read_meta(folder)
        if meta is not None:
            meta.update(changes)
            (folder / META_NAME).write_text(json.dumps(meta), encoding="utf-8")

    # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
    @staticmethod
    def _read_meta(folder: Path) -> Optional[Dict[str, Any]]:
        try:
            meta = json.loads((folder / META_NAME).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        meta["id"] = folder.name
        meta["video"] = (folder / VIDEO_NAME).exists()
        return meta

    # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
    def folder(self, timelapse_id: str) -> Optional[Path]:
        if not _ID.match(timelapse_id):
            return None
        folder = self.root / timelapse_id
        return folder if folder.is_dir() else None

    # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
    def list(self) -> List[Dict[str, Any]]:
        if not self.root.is_dir():
            return []
        items = [meta for folder in self.root.iterdir() if folder.is_dir()
                 for meta in [self._read_meta(folder)] if meta is not None]
        items.sort(key=lambda m: m.get("started_at") or 0, reverse=True)
        return items

    # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
    def frame(self, timelapse_id: str, index: int) -> Optional[Path]:
        folder = self.folder(timelapse_id)
        if folder is None or index < 1:
            return None
        path = folder / f"frame_{index:05d}.jpg"
        return path if path.is_file() else None

    # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
    def video(self, timelapse_id: str) -> Optional[Path]:
        folder = self.folder(timelapse_id)
        path = folder / VIDEO_NAME if folder is not None else None
        return path if path is not None and path.is_file() else None

    # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
    def save(self, timelapse_id: str) -> bool:
        """Keep it: a saved timelapse is no longer one of the RECENT that a
        new print drops."""
        folder = self.folder(timelapse_id)
        if folder is None or self._read_meta(folder) is None:
            return False
        self._update_meta(folder, saved=True, saved_at=self._clock())
        if self._rec is not None and self._rec.folder == folder:
            self._rec.meta.update(saved=True, saved_at=self._clock())
        return True

    # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
    def delete(self, timelapse_id: str) -> bool:
        folder = self.folder(timelapse_id)
        if folder is None:
            return False
        if self._rec is not None and self._rec.folder == folder:
            return False  # still recording
        shutil.rmtree(folder, ignore_errors=True)
        return True

    # @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
    @staticmethod
    def ffmpeg_available() -> bool:
        return shutil.which("ffmpeg") is not None


_service: Optional[TimelapseService] = None


# @intent:INT-0056 Timelapse frames are taken at the slicer's frame points or layer changes and assembled per job
def get_timelapse_service() -> TimelapseService:
    global _service
    if _service is None:
        from domain_file_services import paths

        _service = TimelapseService(paths.TIMELAPSE_DIR)
    return _service


__all__ = ["FramePoint", "TimelapseService", "cut_jpeg", "get_timelapse_service", "layer_lines", "slicer_frames"]
