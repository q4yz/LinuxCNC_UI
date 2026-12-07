"""The print statistics: one row per job, and the totals.

Listens to the :class:`~services.program.JobTracker.JobTracker`: a row is
written when a job ends (file, start, end, duration, result, filament).
The filament comes from the converted file's ``; LINUXCNC_UI_FILAMENT_MM:``
line (``core.gcode_converter``), scaled by how far the job got when it did
not complete. Stored in SQLite (``data/job_history.db``).
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional

from services.program.JobTracker import Job, get_job_tracker

logger = logging.getLogger("backend.services.program.JobHistory")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file TEXT NOT NULL,
    started_at REAL NOT NULL,
    ended_at REAL NOT NULL,
    duration_s REAL NOT NULL,
    result TEXT NOT NULL,
    progress REAL NOT NULL,
    filament_mm REAL
)
"""

#: Shorter jobs are not prints (a mistaken start, a test).
MIN_DURATION_S = 1.0

RESULTS = ("completed", "cancelled", "aborted", "failed")


# @intent:INT-0067 A print is one job from Start to the program's end, kept in the job history
def _filament_of(path: Optional[str]) -> Optional[float]:
    if not path:
        return None
    from core.gcode_converter import read_filament

    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fp:
            head = "".join(fp.readline() for _ in range(12))
    except OSError:
        return None
    return read_filament(head)


class JobHistory:
    def __init__(self, db_path: Path, clock: Callable[[], float] = time.time) -> None:
        self._path = Path(db_path)
        self._clock = clock
        self._lock = threading.Lock()
        self._filament: Dict[int, Optional[float]] = {}  # id(job) -> mm, read at the start

    # @intent:INT-0067 A print is one job from Start to the program's end, kept in the job history
    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        """One connection under the lock: committed and closed after use."""
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self._path)
            try:
                conn.row_factory = sqlite3.Row
                conn.execute(_SCHEMA)
                yield conn
                conn.commit()
            finally:
                conn.close()

    # -- the tracker's events ------------------------------------------------

    # @intent:INT-0067 A print is one job from Start to the program's end, kept in the job history
    def on_job(self, event: str, job: Job, result: Optional[str]) -> None:
        if event == "start":
            self._filament[id(job)] = _filament_of(job.path)
            return
        filament = self._filament.pop(id(job), None)
        if filament is None:
            filament = _filament_of(job.path)
        self.record(job, result or "completed", filament)

    # @intent:INT-0067 A print is one job from Start to the program's end, kept in the job history
    def record(self, job: Job, result: str, filament_total: Optional[float]) -> Optional[int]:
        ended = self._clock()
        duration = max(0.0, ended - job.started_at)
        if duration < MIN_DURATION_S:
            return None
        progress = 1.0 if result == "completed" else job.progress
        filament = None if filament_total is None else round(filament_total * progress, 1)
        with self._db() as conn:
            cur = conn.execute(
                "INSERT INTO jobs (file, started_at, ended_at, duration_s, result, progress, filament_mm)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (job.file, job.started_at, ended, duration, result, progress, filament),
            )
            return int(cur.lastrowid or 0)

    # -- reading ---------------------------------------------------------------

    # @intent:INT-0067 A print is one job from Start to the program's end, kept in the job history
    def jobs(self, limit: int = 100, offset: int = 0) -> List[Dict[str, Any]]:
        with self._db() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs ORDER BY started_at DESC LIMIT ? OFFSET ?", (limit, offset)
            ).fetchall()
        return [dict(row) for row in rows]

    # @intent:INT-0067 A print is one job from Start to the program's end, kept in the job history
    def totals(self) -> Dict[str, Any]:
        with self._db() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS jobs, COALESCE(SUM(duration_s), 0) AS print_time_s,"
                " COALESCE(SUM(filament_mm), 0) AS filament_mm,"
                " COALESCE(MAX(duration_s), 0) AS longest_s FROM jobs"
            ).fetchone()
            by_result = dict(conn.execute("SELECT result, COUNT(*) FROM jobs GROUP BY result").fetchall())
        totals = dict(row)
        totals["by_result"] = {result: int(by_result.get(result, 0)) for result in RESULTS}
        return totals

    # @intent:INT-0067 A print is one job from Start to the program's end, kept in the job history
    def delete(self, job_id: int) -> bool:
        with self._db() as conn:
            return conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,)).rowcount > 0

    # @intent:INT-0067 A print is one job from Start to the program's end, kept in the job history
    def clear(self) -> int:
        with self._db() as conn:
            return conn.execute("DELETE FROM jobs").rowcount


_history: Optional[JobHistory] = None


# @intent:INT-0067 A print is one job from Start to the program's end, kept in the job history
def get_job_history() -> JobHistory:
    """The history, listening to the job tracker (created once)."""
    global _history
    if _history is None:
        from domain_file_services import paths

        _history = JobHistory(paths.JOB_HISTORY_DB)
        get_job_tracker().add_listener(_history.on_job)
    return _history


__all__ = ["JobHistory", "get_job_history"]
