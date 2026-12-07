from typing import Any, Optional, List

from pydantic import ValidationError

from dtos.ServoThreadState import ServoThreadStateDTO
from dtos.LinuxCNCError import LinuxCNCError
from models.ServoThreadStateResponse import ServoThreadStateResponse


class ServoThreadStateMapper:

    # @intent:INT-0041 Mappers turn pins into state DTOs and DTOs into response models, one direction each
    @staticmethod
    def normalize_errors(raw_errors: Any) -> List[LinuxCNCError]:
        """Coerce the upstream ``stat.errors`` / ``state.errors`` shape into
        ``List[LinuxCNCError]``.

        The mock already stores ``{kind, text, time}`` dicts. A real
        LinuxCNC daemon populates ``stat.errors`` with plain strings
        — the ``kind`` is not preserved there, so we wrap the entry
        with ``kind=0`` (the frontend's translation table treats ``0``
        as "raw NML error, see text"). ``time`` defaults to ``None``
        because the daemon does not stamp the bounded history.
        """
        if not raw_errors:
            return []

        normalized: List[LinuxCNCError] = []
        for entry in raw_errors:
            if isinstance(entry, LinuxCNCError):
                normalized.append(entry)
                continue
            if isinstance(entry, dict) and {"kind", "text", "time"} & entry.keys():
                # Pydantic's default ``extra="ignore"`` means an
                # unrecognised-shape dict would otherwise construct
                # silently with every field at its default (an
                # empty-looking error row) instead of falling through
                # to the string wrapper below — only attempt the
                # model construction when the dict actually carries
                # at least one of the fields we understand.
                try:
                    normalized.append(LinuxCNCError(**entry))
                    continue
                except (TypeError, ValueError, ValidationError):
                    # Fall through to the string fallback if the dict
                    # shape is unexpected so the loop never breaks.
                    pass
            normalized.append(
                LinuxCNCError(kind=0, text=str(entry), time=None)
            )
        return normalized

    # @intent:INT-0041 Mappers turn pins into state DTOs and DTOs into response models, one direction each
    @staticmethod
    def from_stat(machine_stat: Any, errors: Optional[List[Any]] = None) -> ServoThreadStateDTO:
        """
        Creates a FULL state DTO directly from the raw hardware stat.
        (We populate all fields so we have a complete baseline to diff against).
        """
        normalized_errors = ServoThreadStateMapper.normalize_errors(errors)

        if machine_stat is None:
            # Safe offline defaults
            return ServoThreadStateDTO(
                task_state=0, estop=1, task_mode=0,
                position=(0.0,) * 9, actual_position=(0.0,) * 9, relative_position=(0.0,) * 9,
                state=0, file="", homed=(0, 0, 0), interp_state=1, g5x_index=1,
                g5x_offset=(0.0,) * 9, g92_offset=(0.0,) * 9, current_line=0, total_lines=0,
                errors=normalized_errors
            )

        actual_position = getattr(machine_stat, 'actual_position', (0.0,) * 9)
        g5x_offset = getattr(machine_stat, 'g5x_offset', (0.0,) * 9)
        g92_offset = getattr(machine_stat, 'g92_offset', (0.0,) * 9)
        tool_offset = getattr(machine_stat, 'tool_offset', (0.0,) * 9)

        relative_position = []
        for i in range(len(actual_position)):
            g5x = g5x_offset[i] if g5x_offset and i < len(g5x_offset) else 0.0
            g92 = g92_offset[i] if g92_offset and i < len(g92_offset) else 0.0
            tool = tool_offset[i] if tool_offset and i < len(tool_offset) else 0.0

            relative_position.append(actual_position[i] - g5x - g92 - tool)

        return ServoThreadStateDTO(
            task_state=getattr(machine_stat, 'task_state', 0),
            estop=getattr(machine_stat, 'estop', 1),
            task_mode=getattr(machine_stat, 'task_mode', 0),
            position=getattr(machine_stat, 'position', (0.0,) * 9),
            actual_position=actual_position,
            relative_position=tuple(relative_position),
            state=getattr(machine_stat, 'state', 0),
            file=getattr(machine_stat, 'file', ""),
            homed=getattr(machine_stat, 'homed', (0, 0, 0)),
            interp_state=getattr(machine_stat, 'interp_state', 1),
            g5x_index=getattr(machine_stat, 'g5x_index', 1),
            g5x_offset=g5x_offset,
            g92_offset=g92_offset,
            current_line=getattr(machine_stat, 'current_line', 0),
            total_lines=getattr(machine_stat, 'total_lines', 0),
            errors=normalized_errors,
        )

    # @intent:INT-0041 Mappers turn pins into state DTOs and DTOs into response models, one direction each
    @staticmethod
    def get_diff_response(new_state: ServoThreadStateDTO, old_state: Optional[ServoThreadStateDTO]) -> ServoThreadStateResponse:
        """
        Compares two DTOs and returns a minimal DTO containing ONLY the changed fields.
        """
        if old_state is None:
            return ServoThreadStateMapper.to_response(new_state)

        diff_data = {}

        new_dict = new_state.model_dump()
        old_dict = old_state.model_dump()

        for key, new_val in new_dict.items():
            old_val = old_dict.get(key)

            if new_val != old_val:
                diff_data[key] = new_val

        return ServoThreadStateResponse(**diff_data)

    # @intent:INT-0041 Mappers turn pins into state DTOs and DTOs into response models, one direction each
    @staticmethod
    def to_response(dto: ServoThreadStateDTO) -> ServoThreadStateResponse:
        """
        One-to-one mapper from internal DTO to the API Response model.
        """
        return ServoThreadStateResponse(**dto.model_dump())