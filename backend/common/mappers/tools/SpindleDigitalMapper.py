from typing import Dict, Any

from core.field_masking import ResponseTier, include_base, include_static
from dtos.pins.HalPin import HalDataType
from dtos.pins.ReadOnlyDynamicHalPin import ReadOnlyDynamicHalPin
from dtos.pins.ReadWriteDynamicHalPin import ReadWriteDynamicHalPin
from dtos.pins.StaticHalPin import StaticHalPin
from dtos.tools import SpindleDigitalPins, SpindleDigitalStateDTO
from dtos.tools.SpindleDigitalDto import DirectionStateType, SpindleDigitalSettingsDTO
from mappers.tools.OptionalMappers import OptionalMappers
from models.tools.SpindleDigitalModels import SpindleDigitalCommand, SpindleDigitalStateResponse


class SpindleDigitalMapper:

    # @intent:INT-0041 Mappers turn pins into state DTOs and DTOs into response models, one direction each
    @classmethod
    def from_dict_to_SpindleDigitalPins(cls, data: Dict[str, Any]) -> SpindleDigitalPins:
        tool_id = str(data["id"])
        suffix = tool_id.replace("spindle_digital", "")

        return SpindleDigitalPins(
            id=tool_id,
            spindle_at_speed=ReadOnlyDynamicHalPin[bool](f"spindle-at-speed{suffix}", HalDataType.BIT, ""),
            target_rpm=ReadOnlyDynamicHalPin(f"TargetRpm{suffix}",HalDataType.FLOAT, ""),
            actual_rpm=ReadOnlyDynamicHalPin(f"rpm-out{suffix}", HalDataType.FLOAT, ""),
            is_connected=ReadOnlyDynamicHalPin(f"is-connected{suffix}", HalDataType.BIT, ""),
            error_count=ReadOnlyDynamicHalPin(f"error-count{suffix}", HalDataType.S32, ""),
            last_error=ReadOnlyDynamicHalPin(f"last-error{suffix}", HalDataType.S32, ""),
            min_rpm=StaticHalPin(OptionalMappers.as_optional_number(data.get("min_rpm"), int) or 0),
            max_rpm=StaticHalPin(OptionalMappers.as_optional_number(data.get("max_rpm"), int) or 24000),
            spindle_forward=ReadOnlyDynamicHalPin(f"spindle-forward{suffix}", HalDataType.BIT, ""),
            spindle_reverse=ReadOnlyDynamicHalPin(f"spindle-reverse{suffix}", HalDataType.BIT, ""),
            absolute_master_override_enable=ReadWriteDynamicHalPin(f"absolute-master-override-enable{suffix}", HalDataType.BIT, ""),
            absolute_master_override=ReadWriteDynamicHalPin(f"absolute-master-override{suffix}", HalDataType.FLOAT, ""),
            override=ReadWriteDynamicHalPin(f"override{suffix}", HalDataType.S32, ""),
        )

    # @intent:INT-0041 Mappers turn pins into state DTOs and DTOs into response models, one direction each
    @classmethod
    def to_state_dto(cls, halpin: SpindleDigitalPins) -> SpindleDigitalStateDTO:
        override_raw = OptionalMappers.as_optional_int(halpin.override.get_value())
        return SpindleDigitalStateDTO(
            id=halpin.id,
            target_rpm=OptionalMappers.as_float(halpin.target_rpm.get_value()),
            actual_rpm=OptionalMappers.as_float(halpin.actual_rpm.get_value()),
            is_connected=OptionalMappers.as_bool(halpin.is_connected.get_value()),
            error_count=OptionalMappers.as_int(halpin.error_count.get_value()),
            last_error=OptionalMappers.as_str(halpin.last_error.get_value()),
            spindle_at_speed=OptionalMappers.as_bool(halpin.spindle_at_speed.get_value()),
            min_rpm=OptionalMappers.as_float(halpin.min_rpm.get_value()),
            max_rpm=OptionalMappers.as_float(halpin.max_rpm.get_value()),
            spindle_forward=OptionalMappers.as_bool(halpin.spindle_forward.get_value()),
            spindle_reverse=OptionalMappers.as_bool(halpin.spindle_reverse.get_value()),
            absolute_master_override_enable = OptionalMappers.as_bool(halpin.absolute_master_override_enable.get_value()),
            absolute_master_override = OptionalMappers.as_optional_float(halpin.absolute_master_override.get_value()),
            override=(override_raw / 100.0) if override_raw is not None else None,
        )

    # @intent:INT-0041 Mappers turn pins into state DTOs and DTOs into response models, one direction each
    @classmethod
    def from_command_to_settings_dto(cls, cmd: "SpindleDigitalCommand") -> SpindleDigitalSettingsDTO:
        """Translates the HTTP command payload into the strict internal domain DTO."""

        action_map = {
            "forward": DirectionStateType.FORWARD,
            "backward": DirectionStateType.BACKWARD,
            # ``continue`` adjusts the override HAL pins without
            # dispatching any M-code — used by the slider-drag /
            # checkbox-toggle debounce in the UI.
            "continue": DirectionStateType.CONTINUE,
            "stop": DirectionStateType.STOP,
        }

        mapped_state = action_map.get(cmd.action.lower(), DirectionStateType.CONTINUE)

        return SpindleDigitalSettingsDTO(
            id=cmd.tool_id,
            speed=cmd.speed,
            master_override=cmd.master_override,
            override=cmd.override,
            master_override_enable=cmd.master_override_enable,
            state=mapped_state
        )

    # @intent:INT-0041 Mappers turn pins into state DTOs and DTOs into response models, one direction each
    @classmethod
    def to_base_response(cls, dto: SpindleDigitalStateDTO) -> "SpindleDigitalStateResponse":
        """Generates the 1Hz live payload."""
        return cls.to_response(dto, ResponseTier.BASE)

    # @intent:INT-0041 Mappers turn pins into state DTOs and DTOs into response models, one direction each
    @classmethod
    def to_static_response(cls, dto: SpindleDigitalStateDTO) -> "SpindleDigitalStateResponse":
        """Generates the static setup payload."""
        return cls.to_response(dto, ResponseTier.STATIC)

    # @intent:INT-0041 Mappers turn pins into state DTOs and DTOs into response models, one direction each
    @classmethod
    def to_response(cls, dto: SpindleDigitalStateDTO, r : ResponseTier = ResponseTier.ALL) -> "SpindleDigitalStateResponse":
        """Translates the internal State DTO to the HTTP Response Model."""

        # Consolidate hardware booleans into the UI string.
        # ``"stop"`` (not ``"idle"``) is the canonical "no spin" state;
        # ``idle`` is reserved for the *machine* state machine elsewhere.
        if dto.spindle_forward:
            state_str = "forward"
        elif dto.spindle_reverse:
            state_str = "backward"
        else:
            state_str = "stop"

        return SpindleDigitalStateResponse(
            type=include_static("spindle_digital", r),
            id=include_static(dto.id, r),
            target_rpm= include_base(dto.target_rpm ,r),
            actual_rpm=include_base(dto.actual_rpm,r),
            is_connected=include_base(dto.is_connected,r),
            error_count=include_base(dto.error_count,r),
            last_error=include_base(dto.last_error,r),
            spindle_at_speed=include_base(dto.spindle_at_speed,r),
            min_rpm= include_static(dto.min_rpm, r),
            max_rpm=include_static(dto.max_rpm, r),
            state=include_base(state_str,r),
            master_override_enable=include_base(dto.absolute_master_override_enable,r),
            master_override=include_base(dto.absolute_master_override,r),
            override=include_base(dto.override,r),
        )