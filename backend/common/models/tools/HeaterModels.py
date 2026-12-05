from typing import Optional

from pydantic import BaseModel, Field


class HeaterCommandStateResponse(BaseModel):
    status: str = Field(default="success")
    id: str = Field(...)
    target: float = Field(...)
    command: str = Field(...)


class HeaterStateResponse(BaseModel):
    # ``type`` / ``id``: static (left out of the base tier — the dict key
    # and the static tier carry them)
    type: Optional[str] = "heater"
    id: Optional[str] = None
    target: Optional[float] = Field(...)
    actual: Optional[float] = Field(...)
    min_temp: Optional[float] = Field(...)
    max_temp: Optional[float] = Field(...)


class HeaterCommand(BaseModel):
    id: str = Field(..., min_length=1)
    target: float = Field(..., ge=0.0, le=400.0)


