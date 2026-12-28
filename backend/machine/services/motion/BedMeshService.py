"""Bed mesh compensation on / off (`.agent/component/bed_mesh.md`)."""
from __future__ import annotations

import logging
from typing import Optional

from dtos.bed_mesh.BedMeshDto import BedMeshPins, BedMeshStateDTO
from mappers.bed_mesh.BedMeshMapper import BedMeshMapper
from services.HalPinService import HalPinService

logger = logging.getLogger("backend.services.bed_mesh")


class BedMeshService(HalPinService):
    def __init__(self) -> None:
        self._pins: Optional[BedMeshPins] = None

    # @intent:INT-0247 Bed mesh compensation on / off (.agent/component/bed_mesh.md)
    def preload_hal_pins(self) -> None:
        self._pins = BedMeshMapper.create_BedMeshPins()

    # @intent:INT-0247 Bed mesh compensation on / off (.agent/component/bed_mesh.md)
    def _bed_mesh_pins(self) -> BedMeshPins:
        if self._pins is None:
            logger.warning("Bed mesh pin used before preload! Forcing late initialization.")
            self.preload_hal_pins()
        assert self._pins is not None
        return self._pins

    # @intent:INT-0247 Bed mesh compensation on / off (.agent/component/bed_mesh.md)
    def state(self) -> BedMeshStateDTO:
        return BedMeshMapper.to_state_dto(self._bed_mesh_pins())

    # @intent:INT-0247 Bed mesh compensation on / off (.agent/component/bed_mesh.md)
    def is_enabled(self) -> bool:
        return self.state().enabled

    # @intent:INT-0247 Bed mesh compensation on / off (.agent/component/bed_mesh.md)
    def set_enabled(self, enabled: bool) -> bool:
        self._bed_mesh_pins().enable.set_value(enabled)
        return self.is_enabled()


_service: Optional[BedMeshService] = None


# @intent:INT-0247 Bed mesh compensation on / off (.agent/component/bed_mesh.md)
def get_bed_mesh_service() -> BedMeshService:
    global _service
    if _service is None:
        _service = BedMeshService()
    return _service


__all__ = ["BedMeshService", "get_bed_mesh_service"]
