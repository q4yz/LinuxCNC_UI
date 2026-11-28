"""Bed mesh compensation (``BedMeshService``, ``BedMeshLoader``): its
webgui pins (netted to the realtime ``bedmesh`` component) and state."""
from __future__ import annotations

from dataclasses import dataclass

from dtos.pins.HalPin import HalPin


@dataclass(frozen=True, slots=True)
class BedMeshPins:
    """``webgui.bed-mesh-*`` -> ``bed-mesh.*`` (``BedMeshWebguiMapper``)."""
    enable: HalPin[bool]
    load_index: HalPin[int]
    load_value: HalPin[float]
    load_strobe: HalPin[bool]
    nx: HalPin[int]
    ny: HalPin[int]
    x_min: HalPin[float]
    x_max: HalPin[float]
    y_min: HalPin[float]
    y_max: HalPin[float]
    commit: HalPin[bool]


@dataclass(frozen=True, slots=True)
class BedMeshStateDTO:
    enabled: bool


__all__ = ["BedMeshPins", "BedMeshStateDTO"]
