"""Wire models of ``/api/v1/system/machine-models``."""
from __future__ import annotations

from pydantic import BaseModel, Field


class MachineModelResponse(BaseModel):
    file: str = Field(..., description="Name the model is stored under; the part's `file` in the setting "
                                       "`viewer.machine_parts`.")


__all__ = ["MachineModelResponse"]
