from typing import Dict, Any, TYPE_CHECKING

from core.field_masking import ResponseTier, include_base, include_static
from dtos.pins.HalPin import  HalDataType
from dtos.pins.ReadWriteDynamicHalPin import ReadWriteDynamicHalPin
from dtos.tools.ExtruderDto import ExtruderPins, ExtruderStateDTO, ExtruderSettingsDTO


from mappers.tools.HeaterMapper import HeaterMapper
from mappers.tools.OptionalMappers import OptionalMappers
from models.tools.ExtruderModels import ExtruderStateResponse

if TYPE_CHECKING:
    from models.tools.ExtruderModels import ExtruderCommand


class ExtruderMapper:

    @classmethod
    def from_dict_to_ExtruderPins(cls, data: Dict[str, Any]) -> ExtruderPins:
        tool_id = str(data["id"])

        position_val = data.get("position", f"{tool_id}_position")

        return ExtruderPins(
            id=tool_id,
            heater=HeaterMapper.from_dict_to_HeaterPins(data),
            position=ReadWriteDynamicHalPin(str(position_val), HalDataType.FLOAT, ""),
        )

    @classmethod
    def to_state_dto(cls, halpin: ExtruderPins, *, include_heater: bool = True) -> ExtruderStateDTO:
        return ExtruderStateDTO(
            id=halpin.id,
            heater=HeaterMapper.to_state_dto(halpin.heater) if include_heater else None,
            position=OptionalMappers.as_float(halpin.position.get_value()),
        )

    @classmethod
    def from_command_to_settings_dto( cls,cmd: "ExtruderCommand", ) -> ExtruderSettingsDTO:

        distance = cmd.distance if cmd.action.lower() == "extrude" else -cmd.distance

        heater_dto = None

        if cmd.heater_action == "set":
            heater_dto = (HeaterMapper.from_command_to_settings_dto(cmd.heater))

        return ExtruderSettingsDTO(
            id=cmd.tool_id,
            heater=heater_dto,
            relative_distance=distance,
            speed=cmd.speed,
        )

    @classmethod
    def to_response(cls, dto, r : ResponseTier = ResponseTier.ALL) -> ExtruderStateResponse:
        heater_resp = (
            HeaterMapper.to_response(dto.heater, r)
            if dto.heater is not None and r != ResponseTier.BASE
            else None
        )
        return ExtruderStateResponse(
            type=include_static("extruder", r),
            id=include_static(dto.id, r),
            # the heater's live values are the snapshot's sensors[<id>]
            heater=include_static(heater_resp, r),
            position=include_base(getattr(dto, "position", 0.0), r)
        )