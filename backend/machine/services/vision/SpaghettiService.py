"""Spaghetti detection: watches a print with the camera (UI setting
``smart.spaghetti``, off by default).

While a program runs, one picture every :attr:`INTERVAL_S` goes to the
chosen detector (``services.vision.detectors``, an exchangeable interface;
``.agent/component/failure_detector.md``). :attr:`CONFIRM` bad pictures in a
row raise the notice in the UI, and pause the print when
``smart.spaghetti_action`` is ``pause``.

It is a helper, not a safety device: a camera or detector that fails never
stops a print, it says so in the console once per print and in the state.

What a detector needs is downloaded when the setting is on and no print
runs, into ``data/detectors/<id>``.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from core.secret_file import DATA_DIR
from core.ui_settings_reader import read_ui_setting
from exceptions import ServiceUnavailableError
from hardware import get_stat_channel, linuxcnc
from models.SpaghettiModels import SpaghettiDetector, SpaghettiHold, SpaghettiState, SpaghettiTest
from services.machine.ConsoleLogger import LogLevel, get_console_logger
from services.program.JobTracker import Job, get_job_tracker
from services.vision.DetectorProcess import DetectorProcess
from services.vision.detectors import DEFAULT_DETECTOR, DETECTORS, DetectorError, FailureDetector

logger = logging.getLogger("backend.vision.spaghetti")

ENABLED_KEY = "smart.spaghetti"
ACTION_KEY = "smart.spaghetti_action"
SENSITIVITY_KEY = "smart.spaghetti_sensitivity"
DETECTOR_KEY = "smart.spaghetti_detector"
DIR_ENV = "LINUXCNC_UI_DETECTORS_DIR"


# @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
def program_moves() -> bool:
    """A program runs and is not paused."""
    stat = get_stat_channel()
    if stat is None:
        return False
    return (getattr(stat, "task_mode", 0) == getattr(linuxcnc, "MODE_AUTO", 2)
            and getattr(stat, "interp_state", 1) != getattr(linuxcnc, "INTERP_IDLE", 1)
            and not getattr(stat, "paused", False))


# @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
def _pause() -> None:
    from services.program.ProgramService import get_program_lifecycle_service

    get_program_lifecycle_service().pause_program()


class SpaghettiService:
    POLL_S = 1.0
    #: A picture this often while printing (s).
    INTERVAL_S = 8.0
    #: Bad pictures in a row that count as a failed print.
    CONFIRM = 3
    #: Pictures in a row without an answer: tell the operator.
    BLIND = 3
    #: After an answered notice, look again only after this (s).
    GRACE_S = 120.0
    #: A failed download is tried again after this (s).
    RETRY_S = 600.0

    def __init__(
        self,
        folder: Path | None = None,
        grabber: Callable[[], Awaitable[bytes | None]] | None = None,
        settings: Callable[[str, Any], Any] = read_ui_setting,
        moves: Callable[[], bool] = program_moves,
        pause: Callable[[], None] = _pause,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._folder = Path(folder or os.environ.get(DIR_ENV) or DATA_DIR / "detectors")
        self._grabber = grabber
        self._settings = settings
        self._moves = moves
        self._pause = pause
        self._clock = clock
        self._task: asyncio.Task[None] | None = None
        self._install: asyncio.Task[None] | None = None
        self._install_error = ""
        self._retry_at = 0.0
        self._process: DetectorProcess | None = None
        self._lock = asyncio.Lock()  # one picture at a time
        self._hold: SpaghettiHold | None = None
        self._picture = int(time.time())
        self._new_job(None)

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    def _new_job(self, job: Job | None) -> None:
        self._job = job
        self._score: float | None = None
        self._bad = 0
        self._errors = 0
        self._reason = ""
        self._ignored = False
        self._stood = False  # not moving since the notice came
        self._next_look = 0.0

    # -- settings and state --------------------------------------------------- #

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    def enabled(self) -> bool:
        return self._settings(ENABLED_KEY, False) is True

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    def _detector(self) -> FailureDetector:
        chosen = str(self._settings(DETECTOR_KEY, DEFAULT_DETECTOR))
        cls = DETECTORS.get(chosen) or DETECTORS[DEFAULT_DETECTOR]
        return cls(self._folder / cls.id)

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    def _threshold(self, detector: FailureDetector) -> float:
        wanted = str(self._settings(SENSITIVITY_KEY, "normal"))
        return detector.thresholds.get(wanted, detector.thresholds["normal"])

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    def hold(self) -> SpaghettiHold | None:
        """Set from a detection until it is answered."""
        return self._hold

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    def state(self) -> SpaghettiState:
        enabled, detector = self.enabled(), self._detector()
        installed = detector.installed()
        reason = ""
        status: Any = "ready"
        if not enabled:
            status = "off"
        elif not installed:
            status, reason = ("error", self._install_error) if self._install_error else ("installing", "")
            if status == "installing" and self._install is None:
                reason = "waits until the print has ended"
        elif self._errors >= self.BLIND:
            status, reason = "error", self._reason
        elif self._job is not None and not self._ignored:
            status, reason = "watching", self._reason
        return SpaghettiState(
            enabled=enabled, status=status, reason=reason, installed=installed,
            detector=SpaghettiDetector(id=detector.id, name=detector.name, license=detector.license,
                                       source=detector.source),
            threshold=self._threshold(detector), score=self._score, ignored=self._ignored)

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    def picture_path(self) -> Path:
        return self._folder / "picture.jpg"

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    def dismiss(self, ignore_print: bool = False) -> None:
        """The operator saw the notice. ``ignore_print``: no more looking at this print."""
        self._hold = None
        self._bad = 0
        self._next_look = self._clock() + self.GRACE_S
        if ignore_print and self._job is not None:
            self._ignored = True

    # -- the loop --------------------------------------------------------------- #

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    async def stop(self) -> None:
        tasks = [t for t in (self._task, self._install) if t is not None]
        self._task = self._install = None
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self._end_process()

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    async def _run(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:  # noqa: BLE001 - the loop keeps going
                logger.exception("spaghetti tick failed")
            await asyncio.sleep(self.POLL_S)

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    async def tick(self) -> None:
        job = get_job_tracker().current()
        if job is not self._job:
            if job is not None:
                self._hold = None
            self._new_job(job)
        if not self.enabled():
            self._hold = None
            self._retry_at, self._install_error = 0.0, ""  # switched on again: tries at once
            await self._end_process()
            return
        detector = self._detector()
        if not detector.installed():
            if job is None:
                self._start_install(detector)
            return
        if job is None or self._ignored:
            await self._end_process()
            return
        if not self._moves():
            self._bad = 0
            self._stood = True
            return
        if self._hold is not None:
            if not self._hold.paused or not self._stood:
                return  # a warning nobody answered yet, or the pause is not in the state yet
            self.dismiss()  # resumed
        if self._clock() < self._next_look:
            return
        self._next_look = self._clock() + self.INTERVAL_S
        await self._look(job, detector)

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    async def _look(self, job: Job, detector: FailureDetector) -> None:
        try:
            frame, score = await self._score_now(detector)
        except DetectorError as exc:
            self._errors += 1
            self._reason = str(exc)
            if self._errors == self.BLIND:
                self._say(f"Spaghetti detection cannot watch this print: {exc}", LogLevel.WARNING)
            return
        self._errors, self._reason, self._score = 0, "", score
        self._bad = self._bad + 1 if score >= self._threshold(detector) else 0
        logger.debug("spaghetti: %.2f (%d in a row)", score, self._bad)
        # the answer took a while: still the same print, running, and wanted?
        if (self._bad < self.CONFIRM or self._ignored or get_job_tracker().current() is not job
                or not self._moves() or not self.enabled()):
            return
        self._bad = 0
        paused = False
        if self._settings(ACTION_KEY, "warn") == "pause":
            try:
                await asyncio.to_thread(self._pause)
                paused = True
            except Exception as exc:  # noqa: BLE001 - the notice still shows
                logger.exception("spaghetti: pausing failed")
                self._say(f"Spaghetti detection could not pause the print: {exc}", LogLevel.ERROR)
        self._keep(frame)
        self._stood = False
        self._hold = SpaghettiHold(score=score, picture=self._picture, paused=paused, file=job.file)
        self._say(f"The print seems to have failed (spaghetti, {score:.0%})."
                  + (" It is paused." if paused else ""), LogLevel.WARNING)

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    async def _score_now(self, detector: FailureDetector) -> tuple[bytes, float]:
        from services.camera.TimelapseService import grab_frame

        async with self._lock:
            frame = await (self._grabber or grab_frame)()
            if not frame:
                raise DetectorError("the camera gives no picture (Settings -> Camera: default device)")
            if self._process is None or self._process.detector_id != detector.id:
                if self._process is not None:
                    await self._process.stop()
                self._process = DetectorProcess(detector.id, detector.folder)
            return frame, await self._process.look(frame)

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    def _keep(self, frame: bytes) -> None:
        path = self.picture_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            part = path.with_suffix(".part")
            part.write_bytes(frame)
            os.replace(part, path)
        except OSError as exc:
            logger.warning("spaghetti: the picture cannot be kept: %s", exc)
        self._picture += 1

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    async def _end_process(self) -> None:
        if self._process is None:
            return
        async with self._lock:
            process, self._process = self._process, None
            if process is not None:
                await process.stop()

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    @staticmethod
    def _say(text: str, level: LogLevel) -> None:
        get_console_logger().log_event(text, level=level, source="SYS")

    # -- installing, testing ------------------------------------------------------ #

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    def _start_install(self, detector: FailureDetector) -> None:
        if self._install is None and self._clock() >= self._retry_at:
            self._install_error = ""
            self._install = asyncio.create_task(self._run_install(detector))

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    async def _run_install(self, detector: FailureDetector) -> None:
        self._say(f"Spaghetti detection: downloading {detector.name} ({detector.license}, {detector.source}).",
                  LogLevel.INFO)
        try:
            await DetectorProcess(detector.id, detector.folder).install()
            self._say("Spaghetti detection is ready.", LogLevel.INFO)
        except (DetectorError, OSError) as exc:
            self._install_error = str(exc)
            self._retry_at = self._clock() + self.RETRY_S
            self._say(f"Spaghetti detection: {exc}", LogLevel.WARNING)
        finally:
            self._install = None

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    async def test(self) -> SpaghettiTest:
        """Look now, print or not; nothing is paused."""
        detector = self._detector()
        if not detector.installed():
            raise ServiceUnavailableError("The detector is not installed. Switch the detection on in "
                                          "Settings -> Smart detection; it is downloaded then.")
        try:
            frame, score = await self._score_now(detector)
        except DetectorError as exc:
            raise ServiceUnavailableError(f"Cannot look: {exc}") from exc
        finally:
            if self._job is None:
                await self._end_process()
        self._keep(frame)
        return SpaghettiTest(score=score, failed=score >= self._threshold(detector), picture=self._picture)


_service: SpaghettiService | None = None


# @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
def get_spaghetti_service() -> SpaghettiService:
    global _service
    if _service is None:
        _service = SpaghettiService()
    return _service


__all__ = ["SpaghettiService", "get_spaghetti_service"]
