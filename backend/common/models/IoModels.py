"""I/O API models (``/api/v1/modules/io``, `.agent/component/io_pins.md`)."""
from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


class IoFan(BaseModel):
    id: str
    value: Optional[float] = Field(None, description="Fan speed, 0 ... 100 %. Not in the static tier.")


class IoOutput(BaseModel):
    id: str
    pwm: Optional[bool] = Field(None, description="PWM (slider) or switched (toggle). Not in the base tier.")
    scale: Optional[float] = Field(
        None, description="A PWM output's full value (the profile's scale). Not in the base tier."
    )
    value: Optional[float] = Field(None, description="PWM: 0 ... scale; switched: 0 or 1. Not in the static tier.")


class IoInput(BaseModel):
    id: str
    value: Optional[bool] = Field(None, description="Not in the static tier.")


class IoAnalogInput(BaseModel):
    id: str
    value: Optional[float] = Field(None, description="Analog input reading. Not in the static tier.")


class IoState(BaseModel):
    fans: List[IoFan] = Field(default_factory=list)
    outputs: List[IoOutput] = Field(default_factory=list)
    inputs: List[IoInput] = Field(default_factory=list)
    analog_inputs: List[IoAnalogInput] = Field(default_factory=list)


class IoSetRequest(BaseModel):
    value: float = Field(..., description="Fan: %, PWM output: 0 ... scale, switched output: 0 / 1.")
