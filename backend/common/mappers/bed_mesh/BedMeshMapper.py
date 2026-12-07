"""Bed mesh compensation: the webgui pins, the state DTO, the response."""
from __future__ import annotations

from dtos.bed_mesh.BedMeshDto import BedMeshPins, BedMeshStateDTO
from dtos.pins.HalPin import HalDataType
from dtos.pins.ReadWriteDynamicHalPin import ReadWriteDynamicHalPin
from models.BedMeshModels import BedMeshEnable


class BedMeshMapper:
    # @intent:INT-0041 Mappers turn pins into state DTOs and DTOs into response models, one direction each
    @staticmethod
    def create_BedMeshPins() -> BedMeshPins:
        # @intent:INT-0041 Mappers turn pins into state DTOs and DTOs into response models, one direction each
        def pin(name: str, kind: HalDataType, what: str) -> ReadWriteDynamicHalPin:
            return ReadWriteDynamicHalPin(f"bed-mesh-{name}", kind, f"Bed mesh: {what}")

        return BedMeshPins(
            enable=pin("enable", HalDataType.BIT, "Z compensation on (bed-mesh.enable)"),
            load_index=pin("load-index", HalDataType.S32, "point to load (row * nx + column)"),
            load_value=pin("load-value", HalDataType.FLOAT, "its height (mm)"),
            load_strobe=pin("load-strobe", HalDataType.BIT, "toggle: load the point"),
            nx=pin("nx", HalDataType.S32, "grid points along X"),
            ny=pin("ny", HalDataType.S32, "grid points along Y"),
            x_min=pin("x-min", HalDataType.FLOAT, "grid's first X (mm)"),
            x_max=pin("x-max", HalDataType.FLOAT, "grid's last X (mm)"),
            y_min=pin("y-min", HalDataType.FLOAT, "grid's first Y (mm)"),
            y_max=pin("y-max", HalDataType.FLOAT, "grid's last Y (mm)"),
            commit=pin("commit", HalDataType.BIT, "toggle: the loaded points become the mesh"),
        )

    # @intent:INT-0041 Mappers turn pins into state DTOs and DTOs into response models, one direction each
    @staticmethod
    def to_state_dto(pins: BedMeshPins) -> BedMeshStateDTO:
        return BedMeshStateDTO(enabled=bool(pins.enable.get_value()))

    # @intent:INT-0041 Mappers turn pins into state DTOs and DTOs into response models, one direction each
    @staticmethod
    def to_response(dto: BedMeshStateDTO) -> BedMeshEnable:
        return BedMeshEnable(enabled=dto.enabled)


__all__ = ["BedMeshMapper"]
