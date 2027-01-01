"""``/api/v1/jobs`` — the print statistics: every job's result and the totals
(``JobHistory``)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from models.PrintStatsModels import JobHistoryResponse, JobRecord, JobTotals
from services.program.JobHistory import get_job_history

router = APIRouter(prefix="/api/v1/jobs", tags=["jobs"])


@router.get("", response_model=JobHistoryResponse, operation_id="getJobHistory",
            summary="The print statistics: totals and the latest jobs")
# @intent:INT-0213 /api/v1/jobs
def get_jobs(limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0)) -> JobHistoryResponse:
    history = get_job_history()
    return JobHistoryResponse(
        totals=JobTotals.model_validate(history.totals()),
        jobs=[JobRecord.model_validate(row) for row in history.jobs(limit, offset)],
    )


@router.delete("/{job_id}", status_code=204, operation_id="deleteJob", summary="Remove one job from the statistics",
               responses={404: {"description": "No such job."}})
# @intent:INT-0213 /api/v1/jobs
def delete_job(job_id: int) -> None:
    if not get_job_history().delete(job_id):
        raise HTTPException(status_code=404, detail=f"No job {job_id}.")


# @intent:INT-0213 /api/v1/jobs
@router.delete("", status_code=204, operation_id="clearJobHistory", summary="Clear the statistics")
def clear_jobs() -> None:
    get_job_history().clear()
