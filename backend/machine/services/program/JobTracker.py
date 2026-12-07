"""One print = one job, from Start until the program has ended.

A print's start runs homing and levelling first (``PrintStartService``:
MANUAL / MDI moves, short idle gaps between them), then ``AUTO_RUN``. From
LinuxCNC's raw state alone the UI saw Busy -> Idle -> Busy -> Running and the
loaded file flickered. The telemetry reports the job instead
(``ServoThreadService``): ``job_active`` from Start until the machine has
been idle for :attr:`SETTLE_S` (finished, stopped, failed), and ``file`` =
the job's file all along — the UI shows Running and the job's program.

How a job ended (the print statistics, ``JobHistory``; the timelapse):

* ``completed`` — the program ran to its end (motion reached the last
  lines of the file);
* ``cancelled`` — Stop;
* ``aborted`` — E-stop or the machine switched off before the end;
* ``failed`` — it went idle before the end otherwise (an error).

Listeners (:meth:`JobTracker.add_listener`) hear the start and the end.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, List, Optional, Tuple

from hardware import linuxcnc

logger = logging.getLogger("backend.services.program.JobTracker")

#: The share of the file's lines motion must reach for ``completed``
#: (``M2`` and the end G-code sit on the last lines).
END_SHARE = 0.98


@dataclass
class Job:
    file: str
    path: Optional[str]
    started_at: float  # wall clock (time.time())
    total_lines: int = 0
    max_line: int = 0  # the furthest line motion has executed
    motion_line: int = 0  # the line motion executes now (stat.motion_line)
    velocity: float = 0.0  # the tool's speed now (stat.current_vel, units/s)

    # @intent:INT-0067 A print is one job from Start to the program's end, kept in the job history
    @property
    def progress(self) -> float:
        if self.total_lines <= 0:
            return 0.0
        return min(1.0, self.max_line / self.total_lines)

    # @intent:INT-0067 A print is one job from Start to the program's end, kept in the job history
    @property
    def reached_end(self) -> bool:
        return self.total_lines > 0 and self.max_line >= self.total_lines * END_SHARE


#: ``(event, job, result)``: event ``"start"`` (result ``None``) or ``"end"``.
Listener = Callable[[str, Job, Optional[str]], None]


# @intent:INT-0067 A print is one job from Start to the program's end, kept in the job history
def _count_lines(path: Optional[str]) -> int:
    if not path:
        return 0
    try:
        with open(path, "rb") as fp:
            return sum(1 for _ in fp)
    except OSError:
        return 0


class JobTracker:
    #: idle this long (after the start) = the job has ended
    SETTLE_S = 2.0

    def __init__(self, clock: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._wall = wall
        self._lock = threading.Lock()
        self._job: Optional[Job] = None
        self._started = 0.0
        self._idle_since: Optional[float] = None
        self._listeners: List[Listener] = []

    # @intent:INT-0067 A print is one job from Start to the program's end, kept in the job history
    @property
    def _file(self) -> Optional[str]:
        return self._job.file if self._job is not None else None

    # @intent:INT-0067 A print is one job from Start to the program's end, kept in the job history
    def add_listener(self, listener: Listener) -> None:
        self._listeners.append(listener)

    # @intent:INT-0067 A print is one job from Start to the program's end, kept in the job history
    def _notify(self, event: str, job: Job, result: Optional[str]) -> None:
        for listener in list(self._listeners):
            try:
                listener(event, job, result)
            except Exception:  # noqa: BLE001 - a listener never breaks the telemetry
                logger.exception("job listener failed on %s", event)

    # @intent:INT-0067 A print is one job from Start to the program's end, kept in the job history
    def current(self) -> Optional[Job]:
        """The running job, ``None`` between jobs."""
        with self._lock:
            return self._job

    # @intent:INT-0067 A print is one job from Start to the program's end, kept in the job history
    def start(self, file: str, path: Optional[str] = None) -> None:
        job = Job(file=file, path=path, started_at=self._wall(), total_lines=_count_lines(path)) if file else None
        with self._lock:
            previous = self._job
            self._job = job
            self._started = self._clock()
            self._idle_since = None
        if previous is not None:
            self._notify("end", previous, "cancelled")
        if job is not None:
            self._notify("start", job, None)

    # @intent:INT-0067 A print is one job from Start to the program's end, kept in the job history
    def stop(self) -> None:
        with self._lock:
            job, self._job = self._job, None
        if job is not None:
            self._notify("end", job, "completed" if job.reached_end else "cancelled")

    # @intent:INT-0067 A print is one job from Start to the program's end, kept in the job history
    def view(self, stat: Any, prestart_running: bool) -> Tuple[bool, Optional[str]]:
        """``(job_active, file)`` for this telemetry frame (ends the job
        once it has settled)."""
        ended: Optional[Tuple[Job, str]] = None
        with self._lock:
            job = self._job
            if job is None or stat is None:
                return False, None
            try:
                job.motion_line = int(getattr(stat, "motion_line", 0) or 0)
                job.max_line = max(job.max_line, job.motion_line)
                job.velocity = abs(float(getattr(stat, "current_vel", 0.0) or 0.0))
            except (TypeError, ValueError):
                pass
            if getattr(stat, "estop", 0) or getattr(stat, "task_state", 0) != getattr(linuxcnc, "STATE_ON", 4):
                self._job = None
                ended = (job, "completed" if job.reached_end else "aborted")
            else:
                idle = getattr(linuxcnc, "INTERP_IDLE", 1)
                if prestart_running or int(getattr(stat, "interp_state", idle) or idle) != idle:
                    self._idle_since = None
                    return True, job.file
                now = self._clock()
                if self._idle_since is None:
                    self._idle_since = now
                if now - self._idle_since >= self.SETTLE_S and now - self._started >= self.SETTLE_S:
                    self._job = None
                    ended = (job, "completed" if job.reached_end else "failed")
                else:
                    return True, job.file
        self._notify("end", *ended)
        return False, None


_tracker: Optional[JobTracker] = None


# @intent:INT-0067 A print is one job from Start to the program's end, kept in the job history
def get_job_tracker() -> JobTracker:
    global _tracker
    if _tracker is None:
        _tracker = JobTracker()
    return _tracker


__all__ = ["Job", "JobTracker", "get_job_tracker"]
