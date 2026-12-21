"""``/api/v1/ams`` — the AMS filament unit (``services.filament.AmsService``)."""
from __future__ import annotations

from pydantic import BaseModel, Field


class AmsSlotResponse(BaseModel):
    index: int = Field(..., description="0-based; the slicer's T<index>.")
    status: str = Field(..., description="'ready' = filament there, 'empty', or what the unit reports.")


class AmsStateResponse(BaseModel):
    configured: bool = Field(..., description="The machine's profile has an [ams].")
    slot_count: int = Field(4, description="Slots T0 ... T<slot_count - 1>.")
    connected: bool = False
    model: str = ""
    firmware: str = ""
    status: str = Field("", description="'ready' or 'busy'.")
    action: str = Field("", description="What it is busy with: feeding, unwinding, ...")
    slots: list[AmsSlotResponse] = Field(default_factory=list)
    current_slot: int = Field(-1, description="The loaded slot: -1 none, -2 unknown.")
    changing: bool = Field(False, description="A tool change (M640) is running.")
    step: str = Field("", description="What the change is doing now.")
    toolhead_sensor: bool | None = Field(None, description="Filament at the toolhead sensor (None: unreadable).")
    hub_sensor: bool | None = Field(None, description="Filament at the hub sensor (None: none or unreadable).")
    last_error: str = Field("", description="The last failed change or the link error.")
    enabled: bool = Field(True, description="The unit may move: out of E-stop, the machine on (and the AMS "
                                            "enable input on).")
    buffer: float | bool | None = Field(None, description="AMS buffer sensor: 0 ... 1 (analog) or on / off "
                                                          "(digital); None: no buffer.")
    following: bool = Field(False, description="The AMS feeds the loaded slot as the buffer asks.")


class AmsChangeRequest(BaseModel):
    slot: int = Field(..., ge=-1, le=3, description="The slot to load; -1 unloads.")


class AmsMoveRequest(BaseModel):
    length: float = Field(..., gt=0, le=2000, description="mm")
    speed: float = Field(25.0, gt=0, le=80, description="mm/s")


class AmsCurrentRequest(BaseModel):
    slot: int = Field(..., ge=-1, le=3, description="The slot that is really loaded (-1: none).")


__all__ = [
    "AmsChangeRequest", "AmsCurrentRequest", "AmsMoveRequest",
    "AmsSlotResponse", "AmsStateResponse",
]
