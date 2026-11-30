"""One print = one job, from Start until the program has ended.

A print's start runs homing and levelling first (``PrintStartService``:
MANUAL / MDI moves, short idle gaps between them), then ``AUTO_RUN``. From
LinuxCNC's raw state alone the UI saw Busy -> Idle -> Busy -> Running and the
loaded file flickered. The telemetry reports the job instead
(``ServoThreadService``): ``job_active`` from Start until the machine has
been idle for :attr:`SETTLE_S` (finished, stopped, failed), and ``file`` =
the job's file all along — the UI shows Running and the job's program.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Optional, Tuple

from hardware import linuxcnc


class JobTracker:
    #: idle this long (after the start) = the job has ended
    SETTLE_S = 2.0

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._file: Optional[str] = None
        self._started = 0.0
        self._idle_since: Optional[float] = None

    def start(self, file: str) -> None:
        with self._lock:
            self._file = file or None
            self._started = self._clock()
            self._idle_since = None

    def stop(self) -> None:
        with self._lock:
            self._file = None

    def view(self, stat: Any, prestart_running: bool) -> Tuple[bool, Optional[str]]:
        """``(job_active, file)`` for this telemetry frame (ends the job
        once it has settled)."""
        with self._lock:
            if self._file is None or stat is None:
                return False, None
            if getattr(stat, "estop", 0) or getattr(stat, "task_state", 0) != getattr(linuxcnc, "STATE_ON", 4):
                self._file = None
                return False, None
            idle = getattr(linuxcnc, "INTERP_IDLE", 1)
            if prestart_running or int(getattr(stat, "interp_state", idle) or idle) != idle:
                self._idle_since = None
                return True, self._file
            now = self._clock()
            if self._idle_since is None:
                self._idle_since = now
            if now - self._idle_since >= self.SETTLE_S and now - self._started >= self.SETTLE_S:
                self._file = None
                return False, None
            return True, self._file


_tracker: Optional[JobTracker] = None


def get_job_tracker() -> JobTracker:
    global _tracker
    if _tracker is None:
        _tracker = JobTracker()
    return _tracker


__all__ = ["JobTracker", "get_job_tracker"]
