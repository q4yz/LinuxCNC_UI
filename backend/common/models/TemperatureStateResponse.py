from typing import Optional

from pydantic import BaseModel, Field


class TemperatureStateResponse(BaseModel):
    # ``type`` / ``id``: static (left out of the base tier)
    type: Optional[str] = "sensor"
    id: Optional[str] = None
    actual: Optional[float] = Field(...)