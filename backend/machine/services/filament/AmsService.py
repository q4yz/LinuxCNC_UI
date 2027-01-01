"""The AMS in the machine backend (``[ams]``): pure HAL-pin facade."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core import filament_contract as contract
from core import motion_io
from core.atomic_json import atomic_write_json
from core.filament_materials import load_materials, save_material
from core.secret_file import DATA_DIR
from exceptions import BadRequestError, ConflictError, ServiceUnavailableError
from models.AmsModels import AmsMaterial, AmsSlotResponse, AmsStateResponse
from models.machineconfig.HardwareJsonModels import Ams, Tool
from services.HalPinService import HalPinService

logger = logging.getLogger("backend.filament.ams_service")

STATE_ENV = "LINUXCNC_UI_AMS_STATE"
DEFAULT_STATE_FILE = DATA_DIR / "ams_state.json"
MAX_LENGTH_MM = 3000.0
MAX_SPEED_MM_S = 200.0
_PARAM = re.compile(r"([A-Za-z_]+)\s*=\s*([-+]?(?:\d+\.?\d*|\.\d+))")
_CHANGE = re.compile(rf"^\s*{contract.M_CODE}\s*P\s*(-?\d+)\s*$", re.IGNORECASE)
_TOOL = re.compile(r"^\s*T\s*(\d+)\s*$", re.IGNORECASE)
_OP_COMMANDS = {
    "AMS_LOAD": (contract.OP_LOAD, True),
    "AMS_UNLOAD": (contract.OP_UNLOAD, False),
    "AMS_FEED_TO_SENSOR": (contract.OP_FEED, True),
    "AMS_ASSIST": (contract.OP_ASSIST, False),
}

_ERR_TEXT = {
    motion_io.ERR_NO_MOTOR: "no such motor",
    motion_io.ERR_GATED: "the machine is in E-stop or off (or a program move is running)",
    motion_io.ERR_ABORTED: "aborted",
    motion_io.ERR_LINK: "the IO board did not answer, or the motor did not start or finish its move",
    motion_io.ERR_BUSY: "the motor still runs another move",
}


#: ``io-<board>.<motor>.mode`` while the motor follows the extruder / buffer
#: (IO_MODE_FOLLOW in the io-board component)
_MODE_FOLLOW = 2
#: LinuxCNC's ``task_state`` in E-stop
_TASK_ESTOP = 1


@dataclass
class AmsPins:
    connected: Any
    current: Any
    abort: Any
    manual_start: Any
    manual_motor: Any
    manual_distance: Any
    manual_speed: Any
    manual_stop: Any
    manual_done: Any
    manual_error: Any
    manual_on_sensor: Any
    manual_moved: Any
    manual_error_code: Any
    slot_sensors: dict[int, Any] = field(default_factory=dict)
    slot_modes: dict[int, Any] = field(default_factory=dict)


class AmsService(HalPinService):
    def __init__(
        self,
        *,
        sensor: Callable[[str], bool | None] | None = None,
        analog: Callable[[str], float | None] | None = None,
        task_state: Callable[[], int | None] | None = None,
        nozzle_temp: Callable[[], float | None] | None = None,
        pins: AmsPins | None = None,
        config: Ams | None = None,
        state_file: Path | None = None,
        materials_file: Path | None = None,
        poll_s: float = 0.01,
    ) -> None:
        self.config = config
        self._pins = pins
        self._sensor = sensor
        self._analog = analog
        self._task_state = task_state
        self._state_file = Path(state_file or os.environ.get(STATE_ENV) or DEFAULT_STATE_FILE)
        self._materials_file = materials_file
        self._materials = load_materials(materials_file)
        self._poll_s = poll_s
        self._loop: asyncio.AbstractEventLoop | None = None
        self._current = contract.NO_SLOT
        self._busy = False
        self.last_error = ""
        self._nozzle_temp = nozzle_temp
        self._nozzle: Tool | None = None

    # -- HAL --------------------------------------------------------------- #

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    def preload_hal_pins(self) -> None:
        if self.config is None:
            from models.machineconfig.HardwareRecords import HardwareRecords
            from services.machine.HardwareConfigService import HardwareConfigService

            payload = HardwareConfigService().load_payload()
            self.config = HardwareRecords.ams(payload)
            if self.config is not None:
                self._nozzle = HardwareRecords.nozzle(payload)
        if self.config is None or self._pins is not None:
            return
        from dtos.pins.HalPin import HalDataType
        from dtos.pins.ReadOnlyDynamicHalPin import ReadOnlyDynamicHalPin
        from dtos.pins.ReadWriteDynamicHalPin import ReadWriteDynamicHalPin

        slot_sensors = {
            slot.index: ReadOnlyDynamicHalPin(
                f"ams-slot-{slot.index}-sensor", HalDataType.BIT, f"AMS slot {slot.index} filament sensor"
            )
            for slot in self.config.slots
            if slot.sensor_pin
        }
        slot_modes = {
            slot.index: ReadOnlyDynamicHalPin(
                f"ams-slot-{slot.index}-mode", HalDataType.S32,
                f"AMS slot {slot.index} motor: 0 idle, 1 move, 2 follows the extruder"
            )
            for slot in self.config.slots
        }
        self._pins = AmsPins(
            connected=ReadOnlyDynamicHalPin("ams-connected", HalDataType.BIT, "AMS IO board connected"),
            current=ReadWriteDynamicHalPin(contract.PIN_CURRENT, HalDataType.FLOAT,
                                           "AMS: the loaded slot (-1 none, -2 unknown)"),
            abort=ReadWriteDynamicHalPin(contract.PIN_ABORT, HalDataType.BIT, "Stop all IO-board motors"),
            manual_start=ReadWriteDynamicHalPin(contract.PIN_MANUAL_START, HalDataType.BIT, "AMS manual move start"),
            manual_motor=ReadWriteDynamicHalPin(contract.PIN_MANUAL_MOTOR, HalDataType.FLOAT, "AMS manual motor id"),
            manual_distance=ReadWriteDynamicHalPin(contract.PIN_MANUAL_DISTANCE, HalDataType.FLOAT, "AMS manual distance (mm)"),
            manual_speed=ReadWriteDynamicHalPin(contract.PIN_MANUAL_SPEED, HalDataType.FLOAT, "AMS manual speed (mm/s)"),
            manual_stop=ReadWriteDynamicHalPin(contract.PIN_MANUAL_STOP, HalDataType.FLOAT, "AMS manual stop mode"),
            manual_done=ReadOnlyDynamicHalPin(contract.PIN_MANUAL_DONE, HalDataType.BIT, "AMS manual move done"),
            manual_error=ReadOnlyDynamicHalPin(contract.PIN_MANUAL_ERROR, HalDataType.BIT, "AMS manual move error"),
            manual_on_sensor=ReadOnlyDynamicHalPin(contract.PIN_MANUAL_ON_SENSOR, HalDataType.BIT, "AMS manual ended on sensor"),
            manual_moved=ReadOnlyDynamicHalPin(contract.PIN_MANUAL_MOVED, HalDataType.FLOAT, "AMS manual moved (mm)"),
            manual_error_code=ReadOnlyDynamicHalPin(contract.PIN_MANUAL_ERROR_CODE, HalDataType.FLOAT, "AMS manual error code"),
            slot_sensors=slot_sensors,
            slot_modes=slot_modes,
        )

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    def apply_initial(self) -> None:
        self._current = self._stored_slot()
        if self._pins is None:
            return
        self._write(self._pins.current, float(self._current))
        self._write(self._pins.abort, False)
        self._write(self._pins.manual_start, False)

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    @staticmethod
    def _write(pin: Any, value: Any) -> None:
        try:
            pin.set_value(value)
        except Exception as exc:  # noqa: BLE001
            logger.warning("AMS: HAL write failed: %s", exc)

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    @staticmethod
    def _read(pin: Any) -> Any:
        try:
            return pin.get_value()
        except Exception as exc:  # noqa: BLE001
            logger.debug("AMS: HAL read failed: %s", exc)
            return None

    # -- lifecycle --------------------------------------------------------- #

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    @property
    def slot_count(self) -> int:
        return len(self.config.slots) if self.config is not None else 4

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    @property
    def configured(self) -> bool:
        return self.config is not None

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    @property
    def changing(self) -> bool:
        return self._busy

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    async def start(self) -> None:
        if self.config is None:
            return
        self._loop = asyncio.get_running_loop()
        self._current = self._stored_slot()
        if self._pins is not None:
            self._write(self._pins.current, float(self._current))
        logger.info("AMS: started (HAL-only, %d slots)", self.slot_count)

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    async def stop(self) -> None:
        self._loop = None

    # -- loaded slot ------------------------------------------------------- #

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    def _stored_slot(self) -> int:
        try:
            value = int(json.loads(self._state_file.read_text(encoding="utf-8")).get("current_slot", contract.NO_SLOT))
        except (OSError, ValueError, AttributeError):
            return contract.NO_SLOT
        valid = (contract.NO_SLOT, contract.UNKNOWN_SLOT, *range(self.slot_count))
        return value if value in valid else contract.NO_SLOT

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    def set_current(self, slot: int) -> None:
        """The operator says which slot is really loaded (after handling it by hand)."""
        if self.config is None:
            raise ConflictError("This machine has no [ams] in its profile.")
        if self._busy:
            raise ConflictError("A tool change or manual move is running.")
        self._store_current(slot)

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    def record_current(self, slot: int) -> None:
        """``M187 P<slot>`` from the tool change's NGC: what is loaded now
        (-2 while filament moves, so an aborted change is not guessed at)."""
        if self.config is None:
            raise ConflictError("This machine has no [ams] in its profile.")
        if slot not in (contract.NO_SLOT, contract.UNKNOWN_SLOT, *range(self.slot_count)):
            raise BadRequestError(f"M187: slot must be -2 to {self.slot_count - 1}, got {slot}")
        self._store_current(slot)

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    def _store_current(self, slot: int) -> None:
        self._current = slot
        self.last_error = ""
        if self._pins is not None:
            self._write(self._pins.current, float(slot))
        try:
            atomic_write_json(self._state_file, {"current_slot": slot})
        except OSError as exc:
            logger.warning("AMS: could not store the loaded slot: %s", exc)

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    def set_material(self, index: int, material: AmsMaterial | None) -> None:
        """The operator says what is in a slot (``None``: forget it). Allowed
        at any time, also while a print runs: nothing moves."""
        if self.config is None:
            raise ConflictError("This machine has no [ams] in its profile.")
        if not 0 <= index < self.slot_count:
            raise BadRequestError(f"slot must be 0-{self.slot_count - 1}, got {index}")
        try:
            self._materials = save_material(index, material, self._materials_file)
        except OSError as exc:
            raise ServiceUnavailableError(f"The material could not be stored: {exc}") from exc

    # -- state ------------------------------------------------------------- #

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    def _default_sensor(self, name: str) -> bool | None:
        from services.io.IoService import get_io_service

        return get_io_service().input_value(name)

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    def _read_sensor(self, name: str | None) -> bool | None:
        if not name:
            return None
        try:
            return (self._sensor or self._default_sensor)(name)
        except Exception as exc:  # noqa: BLE001
            logger.debug("AMS: sensor %r read failed: %s", name, exc)
            return None

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    def _default_analog(self, name: str) -> float | None:
        from services.io.IoService import get_io_service

        return get_io_service().analog_input_value(name)

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    def _read_buffer(self) -> float | bool | None:
        """The ``buffer`` sensor: an [analog_input]'s reading, or for an
        [input_pin] whether the buffer is under tension (``None``: no buffer,
        or unreadable)."""
        name = self.config.buffer if self.config is not None else None
        if not name:
            return None
        try:
            reading = (self._analog or self._default_analog)(name)
        except Exception as exc:  # noqa: BLE001
            logger.debug("AMS: buffer %r read failed: %s", name, exc)
            return None
        if reading is not None:
            return reading
        on = self._read_sensor(name)
        if on is None or self.config is None:
            return None
        # the same sense as ams_feed.comp: on = 1, off = 0
        return on == (self.config.buffer_tension > self.config.buffer_neutral)

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    def _default_task_state(self) -> int | None:
        from hardware.Connection import get_stat_channel

        stat = get_stat_channel()
        if stat is None:
            return None
        stat.poll()
        return int(stat.task_state)

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    def _out_of_estop(self) -> bool:
        """The board's own gate is ``io-<board>.enable``, FALSE in E-stop only
        (a machine that is merely off does not stop it). Without LinuxCNC's
        state: ``True``, the board still refuses."""
        try:
            return (self._task_state or self._default_task_state)() != _TASK_ESTOP
        except Exception as exc:  # noqa: BLE001
            logger.debug("AMS: task state read failed: %s", exc)
            return True

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    def _is_following(self) -> bool:
        """A slot's motor really follows. Not ``ams-feed.active``: that only
        asks for it, also in E-stop, without a link or after a manual move."""
        if self._pins is None:
            return False
        return any(self._read(pin) == _MODE_FOLLOW for pin in self._pins.slot_modes.values())

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    def state(self) -> AmsStateResponse:
        if self.config is None:
            return AmsStateResponse(configured=False)
        connected = bool(self._read(self._pins.connected)) if self._pins is not None else False
        slots: list[AmsSlotResponse] = []
        for slot in self.config.slots:
            idx = slot.index if hasattr(slot, "index") else int(slot)
            pin = self._pins.slot_sensors.get(idx) if self._pins is not None else None
            if pin is not None:
                status = "ready" if bool(self._read(pin)) else "empty"
            else:
                status = "ready"
            slots.append(AmsSlotResponse(index=idx, status=status, material=self._materials.get(idx)))
        return AmsStateResponse(
            configured=True,
            slot_count=self.slot_count,
            connected=connected,
            model="IO Board AMS",
            firmware="HAL",
            status="busy" if self._busy else "ready",
            action="moving" if self._busy else "",
            slots=slots,
            current_slot=self._current,
            changing=self._busy,
            step="",
            toolhead_sensor=self._read_sensor(self.config.toolhead_sensor),
            hub_sensor=self._read_sensor(self.config.hub_sensor),
            last_error=self.last_error,
            enabled=self._out_of_estop(),
            buffer=self._read_buffer(),
            following=self._is_following(),
        )

    # -- manual command port (works while paused) -------------------------- #

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    async def _manual_move(self, index: int, distance: float, speed: float, stop_mode: int = motion_io.STOP_NONE) -> float:
        if self.config is None:
            raise ConflictError("This machine has no [ams] in its profile.")
        if not 0 <= index < self.slot_count:
            raise BadRequestError(f"slot must be 0-{self.slot_count - 1}, got {index}")
        if not 0 < abs(distance) <= MAX_LENGTH_MM:
            raise BadRequestError(f"length must be 1-{MAX_LENGTH_MM:g} mm, got {abs(distance)}")
        if not 0 < speed <= MAX_SPEED_MM_S:
            raise BadRequestError(f"speed must be 1-{MAX_SPEED_MM_S:g} mm/s, got {speed}")
        if self._pins is None:
            raise ServiceUnavailableError("AMS HAL pins are not initialized.")
        if not bool(self._read(self._pins.connected)):
            raise ServiceUnavailableError("The AMS IO board is not connected.")
        if self._busy:
            raise ConflictError("An AMS move is already running.")

        self._busy = True
        try:
            self._write(self._pins.manual_motor, float(index))
            self._write(self._pins.manual_distance, float(distance))
            self._write(self._pins.manual_speed, float(speed))
            self._write(self._pins.manual_stop, float(stop_mode))
            self._write(self._pins.manual_start, True)

            # Wait for ack (manual_done goes False).
            ack_deadline = time.monotonic() + 2.0
            while bool(self._read(self._pins.manual_done)):
                if time.monotonic() >= ack_deadline:
                    self._write(self._pins.manual_start, False)
                    raise ServiceUnavailableError("AMS IO board did not acknowledge move start.")
                await asyncio.sleep(self._poll_s)
            self._write(self._pins.manual_start, False)

            # Wait for completion (manual_done goes True).
            timeout = abs(distance) / speed + 15.0
            deadline = time.monotonic() + timeout
            while not bool(self._read(self._pins.manual_done)):
                if time.monotonic() >= deadline:
                    raise ServiceUnavailableError("AMS manual move timed out.")
                await asyncio.sleep(self._poll_s)

            if bool(self._read(self._pins.manual_error)):
                code = round(float(self._read(self._pins.manual_error_code) or 0))
                reason = _ERR_TEXT.get(code, f"error code {code}")
                self.last_error = f"AMS: {reason}"
                raise ConflictError(self.last_error)

            self.last_error = ""
            return float(self._read(self._pins.manual_moved) or 0.0)
        finally:
            self._busy = False

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    async def feed(self, index: int, length: float, speed: float) -> None:
        await self._manual_move(index, abs(length), speed)

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    async def unwind(self, index: int, length: float, speed: float) -> None:
        await self._manual_move(index, -abs(length), speed)

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    def abort_all(self, active: bool) -> None:
        """Drive ``webgui.io-abort`` (TRUE holds all IO-board motors stopped)."""
        if self._pins is not None:
            self._write(self._pins.abort, bool(active))

    # -- console / MDI / macro helpers ------------------------------------- #

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    def run_op_blocking(self, op: int, slot: int = contract.NO_SLOT, timeout: float = 900.0) -> None:
        """Run M640–M644 through MDI (for macros and console commands)."""
        if self.config is None:
            raise ConflictError("This machine has no [ams] in its profile.")
        from services.machine.StateService import get_state_service

        if op == contract.OP_CHANGE:
            cmd = f"M640 P{slot}"
        elif op == contract.OP_UNLOAD:
            cmd = "M641"
        elif op == contract.OP_LOAD:
            cmd = f"M642 P{slot}"
        elif op == contract.OP_FEED:
            cmd = f"M643 P{slot}"
        elif op == contract.OP_ASSIST:
            cmd = f"M644 P{1 if slot > 0 else 0}"
        else:
            raise BadRequestError(f"unknown AMS operation {op}")
        get_state_service().run_mdi(cmd)

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    def translate_mdi(self, command: str) -> str:
        """``T<n>`` / ``AMS_CHANGE_TOOL TOOL=<n>`` typed in MDI -> ``M640 P<n>``."""
        if self.config is None:
            return command
        match = _TOOL.match(command)
        if match is None and command.strip().upper().startswith("AMS_CHANGE_TOOL"):
            match = re.search(r"TOOL\s*=\s*(-?\d+)", command, re.IGNORECASE)
        return f"{contract.M_CODE} P{int(match.group(1))}" if match else command

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    def _default_nozzle_temp(self) -> float | None:
        from services.temperature.TemperatureService import get_temperature_service

        states = get_temperature_service().get_states()
        return next((s.actual_temperature for s in states if self._nozzle and s.id == self._nozzle.id), None)

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    def _nozzle_cold(self) -> bool:
        """``ams_change.ngc`` refuses the change: the nozzle is below its
        ``min_extrude_temp``. Unreadable: ``False``, the NGC decides."""
        if self._nozzle is None:
            return False
        try:
            actual = (self._nozzle_temp or self._default_nozzle_temp)()
        except Exception as exc:  # noqa: BLE001
            logger.debug("AMS: nozzle temperature read failed: %s", exc)
            return False
        return actual is not None and actual < self._nozzle.extrude_limit

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    def home_xy_first(self, command: str, then: Callable[[], None]) -> bool:
        """A typed tool change parks and cuts at machine positions, which mean
        nothing before X and Y are homed (``NO_FORCE_HOMING``): home those two,
        then run ``then``. Not Z: a print may be on the bed, and the change
        only lifts Z relative to where it is. False: nothing to home."""
        match = _CHANGE.match(command)
        if self.config is None or match is None:
            return False
        if self._current in (contract.UNKNOWN_SLOT, int(match.group(1))):
            return False  # refused, or already loaded: the change does not move the head
        if self._nozzle_cold():
            return False  # refused as well
        from services.motion.HomingRoutineService import get_homing_routine_service

        homing = get_homing_routine_service()
        if homing.xy_homed():
            return False
        homing.start_xy(then)
        return True

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    def run_command(self, command: str) -> bool:
        """``AMS_FEED`` / ``AMS_RETRACT`` / ``AMS_LOAD`` / ``AMS_UNLOAD`` /
        ``AMS_FEED_TO_SENSOR`` / ``AMS_ASSIST`` typed in the console."""
        upper = command.strip().upper()
        if not upper.startswith("AMS_") or upper.startswith("AMS_CHANGE_TOOL"):
            return False
        params = {k.upper(): float(v) for k, v in _PARAM.findall(command)}
        word = upper.split()[0]
        if word in ("AMS_FEED", "AMS_RETRACT"):
            index, length = int(params.get("INDEX", -1)), params.get("LENGTH")
            if length is None:
                raise BadRequestError(f"{word} INDEX=<0-3> LENGTH=<mm> [SPEED=<mm/s>]")
            speed = params.get("SPEED", 25.0)
            coro = self.feed(index, length, speed) if word == "AMS_FEED" else self.unwind(index, length, speed)
            self._run_from_thread(coro)
            return True
        if word in _OP_COMMANDS:
            op, needs_index = _OP_COMMANDS[word]
            if needs_index and "INDEX" not in params:
                raise BadRequestError(f"{word} INDEX=<0-{self.slot_count - 1}>")
            slot = int(params.get("ON", 1)) if op == contract.OP_ASSIST else int(params.get("INDEX", -1))
            self.run_op_blocking(op, slot)
            return True
        raise BadRequestError(f"Unknown AMS command {word}")

    # @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
    def _run_from_thread(self, coro: Any, timeout: float = 30.0) -> None:
        if self._loop is None:
            coro.close()
            raise ConflictError("This machine has no [ams] in its profile.")
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self._loop:
            self._loop.create_task(coro)
            return
        asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout=timeout)


_service: AmsService | None = None


# @intent:INT-0232 The AMS in the machine backend ([ams]): pure HAL-pin facade
def get_ams_service() -> AmsService:
    global _service
    if _service is None:
        _service = AmsService()
    return _service


__all__ = ["AmsPins", "AmsService", "get_ams_service"]
