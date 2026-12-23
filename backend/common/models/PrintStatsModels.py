"""The print statistics (``/api/v1/jobs``) and timelapses (``/api/v1/timelapse``)."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

JobResult = Literal["completed", "cancelled", "aborted", "failed"]


class JobRecord(BaseModel):
    id: int
    file: str
    started_at: float = Field(..., description="Start, Unix time (s).")
    ended_at: float = Field(..., description="End, Unix time (s).")
    duration_s: float
    result: JobResult = Field(..., description="completed / cancelled (Stop) / aborted (E-stop, power off) / failed.")
    progress: float = Field(..., description="How far the job got, 0..1.")
    filament_mm: Optional[float] = Field(None, description="Filament used (mm); none for a file without the figure.")


class JobResultCounts(BaseModel):
    completed: int = 0
    cancelled: int = 0
    aborted: int = 0
    failed: int = 0


class JobTotals(BaseModel):
    jobs: int
    print_time_s: float
    filament_mm: float
    longest_s: float
    by_result: JobResultCounts


class JobHistoryResponse(BaseModel):
    totals: JobTotals
    jobs: list[JobRecord]


class Timelapse(BaseModel):
    id: str
    file: str
    started_at: float
    ended_at: Optional[float] = None
    frames: int
    layers: int = 0
    fps: int = 30
    video: bool = Field(False, description="An MP4 was rendered (ffmpeg installed).")
    recording: bool = Field(False, description="The print is still running.")
    saved: bool = Field(False, description="Kept: not one of the last prints a new print drops.")
    mode: str = Field("layer", description="When frames were taken: slicer (its timelapse frames), "
                                           "layer (each layer change) or interval (every 30 s).")
    rotate: int = Field(0, description="Camera quarter-turn rotation in degrees (0, 90, 180, 270).")
    mirror: bool = Field(False, description="Camera horizontal mirror flag.")


class TimelapseList(BaseModel):
    enabled: bool = Field(..., description="UI setting timelapse.enabled: record every print.")
    ffmpeg: bool = Field(..., description="ffmpeg is installed: finished timelapses get an MP4.")
    recent_limit: int = Field(3, description="How many of the last prints are kept unsaved.")
    timelapses: list[Timelapse] = Field(..., description="Newest first, recent and saved.")


__all__ = ["JobHistoryResponse", "JobRecord", "JobResultCounts", "JobTotals", "Timelapse", "TimelapseList"]
