"""``/api/v1/bed-check`` — is the bed empty before Z homes (``services.vision.BedCheckService``)."""
from __future__ import annotations

from pydantic import BaseModel, Field


class BedPoint(BaseModel):
    x: float = Field(..., ge=-1, le=2, description="Part of the picture's width.")
    y: float = Field(..., ge=-1, le=2, description="Part of the picture's height.")


class BedArea(BaseModel):
    x0: float = Field(..., ge=0, le=1)
    y0: float = Field(..., ge=0, le=1)
    x1: float = Field(..., ge=0, le=1)
    y1: float = Field(..., ge=0, le=1)


class BedReferenceRequest(BaseModel):
    corners: list[BedPoint] = Field(..., min_length=4, max_length=4, description="The bed's corners in the "
                                                                                 "picture last taken.")
    hidden: BedArea | None = Field(None, description="Where the head hides the bed (ignored).")


class BedReferenceResponse(BedReferenceRequest):
    id: int


class BedCheckResult(BaseModel):
    clear: bool | None = Field(None, description="None: it cannot tell.")
    reason: str = ""
    size_percent: float = Field(0.0, description="The largest thing found, percent of the bed.")
    outline: list[BedPoint] = Field(default_factory=list, description="The bed as found.")
    patch: list[BedPoint] = Field(default_factory=list, description="Around the thing found.")
    picture: int = Field(0, description="Changes with every picture (for the image URL).")


class BedCheckHold(BaseModel):
    """In the 1 Hz snapshot while a homing was refused."""

    reason: str
    picture: int


class BedCheckState(BaseModel):
    enabled: bool = Field(..., description="Settings -> Smart detection.")
    references: list[BedReferenceResponse] = Field(default_factory=list)
    last: BedCheckResult | None = None
    skip_next: bool = Field(False, description="The next homing runs without the check.")


__all__ = ["BedArea", "BedCheckHold", "BedCheckResult", "BedCheckState", "BedPoint", "BedReferenceRequest",
           "BedReferenceResponse"]
