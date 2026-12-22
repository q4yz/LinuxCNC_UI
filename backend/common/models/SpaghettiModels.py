"""``/api/v1/spaghetti`` — has the running print failed (``services.vision.SpaghettiService``)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class SpaghettiDetector(BaseModel):
    id: str
    name: str
    license: str
    source: str


class SpaghettiHold(BaseModel):
    """In the 1 Hz snapshot from a detection until somebody answers it."""

    score: float
    picture: int = Field(..., description="Changes with every picture (for the image URL).")
    paused: bool = Field(..., description="The print was paused; else this is only a warning.")
    file: str = ""


class SpaghettiState(BaseModel):
    enabled: bool = Field(..., description="Settings -> Smart detection.")
    status: Literal["off", "installing", "error", "ready", "watching"]
    reason: str = Field("", description="What is wrong, or why it does not look now.")
    detector: SpaghettiDetector
    installed: bool = False
    threshold: float = Field(..., description="A picture counts as failed from this score.")
    score: float | None = Field(None, description="Of the last picture of this print, 0 (fine) ... 1 (failed).")
    ignored: bool = Field(False, description="Switched off for the running print.")


class SpaghettiTest(BaseModel):
    score: float
    failed: bool
    picture: int


__all__ = ["SpaghettiDetector", "SpaghettiHold", "SpaghettiState", "SpaghettiTest"]
