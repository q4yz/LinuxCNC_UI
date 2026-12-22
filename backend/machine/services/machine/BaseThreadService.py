import time
from typing import Dict, List, Optional, Union

from core.field_masking import ResponseTier
from mappers.BaseThreadSnapshotMapper import BaseThreadSnapshotMapper
from models.BaseThreadStateResponse import BaseThreadSnapshotResponse
from mappers.axis.AxisMapper import AxisMapper
from mappers.axis.SpeedOverrideMapper import SpeedOverrideMapper
from models.AxisModels import AxisStateResponse
from mappers.mcu.McuMapper import McuMapper
from models.AmsModels import AmsStateResponse
from models.IoModels import IoState
from models.PrintTuningModels import PrintTuningState
from models.LedModels import Led
from models.McuModels import McuStateResponse
from services.machine.McuService import get_mcu_service
from services.vision.BedCheckService import get_bed_check_service
from services.vision.SpaghettiService import get_spaghetti_service
from services.motion.AxisService import get_axis_service
from models.program.ProgramModels import ProgramProgressResponse
from services.program.ProgramService import get_program_lifecycle_service
from mappers.temperature.TemperatureResponseMapper import TemperatureResponseMapper
from models.TemperatureStateResponse import TemperatureStateResponse
from services.temperature.TemperatureService import get_temperature_service
from mappers.tools.ToolResponseMapper import ToolResponseMapper, ToolStateResponseModel
from models.tools.HeaterModels import HeaterStateResponse
from services.tools.ToolsService import get_tools_service
from core.NonRepeatingLogger import NonRepeatingLogger

logger = NonRepeatingLogger("backend.services.base_thread")


class BaseThreadSnapshotService:
    """Service responsible for aggregating and building the base-thread snapshots."""

    def __init__(self):
        self.tool_service = get_tools_service()
        self.axes_service = get_axis_service()
        self.temperature_service = get_temperature_service()
        self.program_service = get_program_lifecycle_service()#
        self.mcu_service = get_mcu_service()

        # --- MAIN ENGINE ---

    # @intent:INT-0060 Telemetry is a 10 Hz servo-thread WebSocket and a 1 Hz base-thread snapshot
    def get_snapshot(self, mode: ResponseTier = ResponseTier.ALL) -> BaseThreadSnapshotResponse:
        """Assembles the snapshot based on the requested mode."""
        started = time.monotonic()

        logger.debug("base_thread.snapshot: assembling dashboard payload mode=%s", mode.value)

        # Program progress (current G-code line) has no static config, so only fetch it for BASE or ALL
        include_progress = (mode in {ResponseTier.BASE, ResponseTier.ALL})

        progress = self._read_progress() if include_progress else None

        # Tools, Sensors, and Axes all have both static (limits, max_rpm) and base (actual_rpm, pos) data.
        # We fetch them every time, but pass the `mode` down so the mappers can strip out the irrelevant fields.
        sensors = self._sensors_snapshot(mode)
        tools = self._tools_snapshot(mode)
        # every axis field is static: nothing to send on the 1 Hz tier
        axis = self._axis_state(mode) if mode != ResponseTier.BASE else None
        # MCUs are purely static config — nothing to send on the 1 Hz tier.
        mcus = self._mcu_state(mode) if mode != ResponseTier.BASE else None
        # Live override values — nothing to send on the static tier.
        speed_override = (
            SpeedOverrideMapper.to_response(self.axes_service.get_speed_override(), mode)
            if mode != ResponseTier.STATIC
            else None
        )

        # Fans / output / input pins and LED colours: live, so the
        # dashboard needs no polls of its own (base / all tiers).
        io = self._io_state(mode)
        leds = self._led_state() if include_progress else None
        # print tuning and the AMS: live, no endpoints of their own to poll
        print_tuning = self._print_tuning_state() if include_progress else None
        ams = self._ams_state() if include_progress else None
        bed_check = get_bed_check_service().hold() if include_progress else None
        spaghetti = get_spaghetti_service().hold() if include_progress else None

        elapsed_ms = (time.monotonic() - started) * 1000.0
        logger.debug(
            "base_thread.snapshot: assembled sensors=%d tools=%d in %.1fms",
            len(sensors) if sensors else 0,
            len(tools) if tools else 0,
            elapsed_ms,
        )

        return BaseThreadSnapshotMapper.to_response(
            progress=progress,
            sensors=sensors,
            tools=tools,
            axis=axis,
            mcus=mcus,
            speed_override=speed_override,
            io=io,
            leds=leds,
            print_tuning=print_tuning,
            ams=ams,
            bed_check=bed_check,
            spaghetti=spaghetti,
        )

        # --- WRAPPERS ---

    # @intent:INT-0060 Telemetry is a 10 Hz servo-thread WebSocket and a 1 Hz base-thread snapshot
    def get_base_response(self) -> BaseThreadSnapshotResponse:
        """Returns ONLY the dynamic 1Hz data."""
        return self.get_snapshot(ResponseTier.BASE)

    # @intent:INT-0060 Telemetry is a 10 Hz servo-thread WebSocket and a 1 Hz base-thread snapshot
    def get_static_response(self) -> BaseThreadSnapshotResponse:
        """Returns ONLY the static machine configuration."""
        return self.get_snapshot(ResponseTier.STATIC)

    # @intent:INT-0060 Telemetry is a 10 Hz servo-thread WebSocket and a 1 Hz base-thread snapshot
    def _read_progress(self) -> ProgramProgressResponse:
        progress = self.program_service.progress_program()
        logger.debug(
            "base_thread.snapshot: progress built file=%r current=%d total=%d interp=%d",
            progress.file,
            progress.current_line,
            progress.total_lines,
            progress.interp_state,
        )
        return progress

    # @intent:INT-0060 Telemetry is a 10 Hz servo-thread WebSocket and a 1 Hz base-thread snapshot
    def _tools_snapshot(self, mode: ResponseTier) -> Dict[str, ToolStateResponseModel]:
        """Build the operator-facing tool list via the tool mappers."""
        logger.debug("base_thread.snapshot: building tools overlay")
        out: Dict[str, ToolStateResponseModel] = {}

        states = self.tool_service.get_states()
        logger.debug("base_thread.snapshot: tools service returned %d state(s)", len(states))

        for state in states:
            # Pass the mode down to the factory!
            response_model: ToolStateResponseModel = ToolResponseMapper.to_response(state, mode)
            if response_model is not None:
                # keyed by the state's id: the base tier leaves the response's out
                out[str(state.id)] = response_model

        if not states:
            logger.warning(
                "base_thread.snapshot: tools overlay is empty — check hardware.json "
                "tools[] and the spindle pin subscriptions"
            )
        return out

    # @intent:INT-0060 Telemetry is a 10 Hz servo-thread WebSocket and a 1 Hz base-thread snapshot
    def _sensors_snapshot(self, mode: ResponseTier) -> Dict[str, Union[HeaterStateResponse, TemperatureStateResponse]]:
        """Build the sensors dictionary using the strongly typed response models."""
        logger.debug("base_thread.snapshot: building sensors overlay")
        out: Dict[str, Union[HeaterStateResponse, TemperatureStateResponse]] = {}

        states = self.temperature_service.get_states()
        logger.debug("base_thread.snapshot: temperature service returned %d state(s)", len(states))

        for state in states:
            # Pass the mode down to the factory!
            response_model = TemperatureResponseMapper.to_response(state, mode)
            if response_model is not None:
                out[str(state.id)] = response_model

        if not out:
            logger.warning(
                "base_thread.snapshot: sensors overlay is empty — check hardware.json "
                "temperature_sensors[] / tools[] heater declarations"
            )
        return out

    # @intent:INT-0060 Telemetry is a 10 Hz servo-thread WebSocket and a 1 Hz base-thread snapshot
    def _axis_state(self, mode: ResponseTier) -> Dict[str, AxisStateResponse]:
        out = {}
        for axis in self.axes_service.get_axis():
            # Pass the mode down to the mapper!
            response = AxisMapper.to_response(axis, mode)
            out[response.id] = response
        return out



    # @intent:INT-0060 Telemetry is a 10 Hz servo-thread WebSocket and a 1 Hz base-thread snapshot
    @staticmethod
    def _io_state(mode: ResponseTier = ResponseTier.ALL) -> Optional[IoState]:
        from mappers.io.IoMapper import IoMapper
        from services.io.IoService import get_io_service

        try:
            return IoMapper.to_response(get_io_service().state(), mode)
        except Exception as exc:  # noqa: BLE001 - one block must not cost the snapshot
            logger.warning("base_thread.snapshot: io state failed: %s", exc)
            return None

    # @intent:INT-0060 Telemetry is a 10 Hz servo-thread WebSocket and a 1 Hz base-thread snapshot
    @staticmethod
    def _led_state() -> Optional[List[Led]]:
        from mappers.leds.LedMapper import LedMapper
        from services.io.LedService import get_led_service

        try:
            return [LedMapper.to_response(led) for led in get_led_service().state()]
        except Exception as exc:  # noqa: BLE001
            logger.warning("base_thread.snapshot: led state failed: %s", exc)
            return None

    # @intent:INT-0060 Telemetry is a 10 Hz servo-thread WebSocket and a 1 Hz base-thread snapshot
    @staticmethod
    def _print_tuning_state() -> Optional[PrintTuningState]:
        from mappers.print_tuning.PrintTuningMapper import PrintTuningMapper
        from services.program.PrintTuningService import get_print_tuning_service, loaded_program_line

        try:
            path, line = loaded_program_line()
            return PrintTuningMapper.to_response(get_print_tuning_service().state(path, line))
        except Exception as exc:  # noqa: BLE001
            logger.warning("base_thread.snapshot: print tuning state failed: %s", exc)
            return None

    # @intent:INT-0060 Telemetry is a 10 Hz servo-thread WebSocket and a 1 Hz base-thread snapshot
    @staticmethod
    def _ams_state() -> Optional[AmsStateResponse]:
        from services.filament.AmsService import get_ams_service

        try:
            state = get_ams_service().state()
        except Exception as exc:  # noqa: BLE001
            logger.warning("base_thread.snapshot: AMS state failed: %s", exc)
            return None
        return state if state.configured else None

    # @intent:INT-0060 Telemetry is a 10 Hz servo-thread WebSocket and a 1 Hz base-thread snapshot
    def _mcu_state(self, mode: ResponseTier) -> Dict[str, McuStateResponse]:
        out = {}
        for mcu in self.mcu_service.get_halpins():
            response = McuMapper.to_response(mcu, mode)
            out[response.id] = response
        return out


_SERVICE_INSTANCE = None


# @intent:INT-0060 Telemetry is a 10 Hz servo-thread WebSocket and a 1 Hz base-thread snapshot
def get_base_thread_service() -> BaseThreadSnapshotService:
    global _SERVICE_INSTANCE
    if _SERVICE_INSTANCE is None:
        _SERVICE_INSTANCE = BaseThreadSnapshotService()
    return _SERVICE_INSTANCE