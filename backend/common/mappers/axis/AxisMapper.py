from typing import Dict, Any, Optional

from core.field_masking import ResponseTier, include_static
from dtos.axis.AxisDto import AxisStateDTO
from models.AxisModels import AxisStateResponse


class AxisMapper:
    """Converts between ``hardware.json`` axis records and the
    runtime ``AxisStateDTO`` / ``AxisStateResponse`` pair.

    The compiler emits ``hardware.json`` axes with a string ``id``
    (the canonical LinuxCNC letter — ``x``, ``y``, ``z``, ``a``, ...)
    plus a ``joint_numbers`` list of every driving joint. The runtime
    mapper copies those fields straight onto the DTO and onto the
    Pydantic response.
    """

    # @intent:INT-0041 Mappers turn pins into state DTOs and DTOs into response models, one direction each
    @staticmethod
    def _positive(raw: Any) -> Optional[float]:
        """A limit is only real when it is a positive number; anything
        else (missing, 0, garbage) is unknown — never a guessed value."""
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return None
        return value if value > 0 else None

    # @intent:INT-0041 Mappers turn pins into state DTOs and DTOs into response models, one direction each
    @classmethod
    def from_dict_to_dto(cls, data: Dict[str, Any]) -> AxisStateDTO:
        return AxisStateDTO(
            id=str(data.get("id", "")),
            joint_numbers=list(data.get("joint_numbers", [])),
            min_limit=float(data.get("position_min", 0.0)),
            max_limit=float(data.get("position_max", 0.0)),
            max_velocity=cls._positive(data.get("max_velocity")),
            max_acceleration=cls._positive(data.get("max_acceleration")),
        )

    # @intent:INT-0041 Mappers turn pins into state DTOs and DTOs into response models, one direction each
    @classmethod
    def to_response(cls, dto: AxisStateDTO, r: ResponseTier = ResponseTier.ALL) -> AxisStateResponse:
        return AxisStateResponse(
            id=dto.id,
            joint_numbers=include_static(dto.joint_numbers, r),
            min_limit=include_static(dto.min_limit, r),
            max_limit=include_static(dto.max_limit, r),
            max_velocity=include_static(dto.max_velocity, r),
            max_acceleration=include_static(dto.max_acceleration, r),
        )
