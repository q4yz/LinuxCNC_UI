from typing import Union, Optional

from core.field_masking import ResponseTier
from mappers.tools.SpindleDigitalMapper import SpindleDigitalMapper
from mappers.tools.ExtruderMapper import ExtruderMapper
from mappers.tools.HeaterMapper import HeaterMapper
from models.tools.ExtruderModels import ExtruderStateResponse
from models.tools.HeaterModels import HeaterStateResponse
from models.tools.SpindleDigitalModels import SpindleDigitalStateResponse



ToolStateResponseModel = Union[
    SpindleDigitalStateResponse,
    HeaterStateResponse,
    ExtruderStateResponse
]


class ToolResponseMapper:
    """Translates internal Tool Domain DTOs into flattened HTTP Response models."""

    # @intent:INT-0041 Mappers turn pins into state DTOs and DTOs into response models, one direction each
    @staticmethod
    def to_response(state_dto, mode: ResponseTier = ResponseTier.ALL) -> Optional[ToolStateResponseModel]:
        """The master factory engine with mode projection."""

        # Note: Swap these to `isinstance(state_dto, YourDTOClass)` using your actual DTO classes
        type_name = state_dto.__class__.__name__

        if type_name == "SpindleDigitalStateDTO":
            return SpindleDigitalMapper.to_response(state_dto, mode)

        if type_name == "HeaterStateDTO":
            # the base tier has every heater's live values once, in the
            # snapshot's sensors: not again as a tool
            if mode == ResponseTier.BASE:
                return None
            return HeaterMapper.to_response(state_dto, mode)

        if type_name == "ExtruderStateDTO":
            return ExtruderMapper.to_response(state_dto, mode)

        return None

    # --- Quality-of-Life Wrappers ---

    # @intent:INT-0041 Mappers turn pins into state DTOs and DTOs into response models, one direction each
    @staticmethod
    def to_base_response(state_dto) -> Optional[ToolStateResponseModel]:
        """Generates ONLY the 1Hz live dynamic fields for the tool."""
        return ToolResponseMapper.to_response(state_dto, ResponseTier.BASE)

    # @intent:INT-0041 Mappers turn pins into state DTOs and DTOs into response models, one direction each
    @staticmethod
    def to_static_response(state_dto) -> Optional[ToolStateResponseModel]:
        """Generates ONLY the static configuration fields for the tool."""
        return ToolResponseMapper.to_response(state_dto, ResponseTier.STATIC)