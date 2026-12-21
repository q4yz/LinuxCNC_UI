"""The ACE Pro in the machine backend (``[ace]``): the link, the tool
change hand-over, manual moves, the dryer.

* **Hand-over** (``core.ace_contract``): ``ace_change.ngc`` raises
  ``webgui.ace-request`` with the slot on ``webgui.ace-slot``; this runs
  :class:`AceChanger` and answers with ``webgui.ace-done`` (and
  ``webgui.ace-error`` when it failed), cleared when the request drops.
  ``webgui.ace-current`` is the loaded slot (-1 none, -2 unknown), kept
  across restarts (``backend/data/ace_state.json``) as far as the toolhead
  sensor agrees.
* **Sensors**: the ``[input_pin]``s ``[ace]`` names, read through
  :class:`services.io.IoService` (``webgui.<name>``).
* **Without hardware** (no HAL, or ``LINUXCNC_UI_ACE_SIM=1``): a simulated
  ACE, whose filament path also drives the sensors.
* **AMS** (``[ams]`` in place of ``[ace]``, ``config.ams``): a Remora AMS
  node (:mod:`.ams`) drives the slots; the hand-over, the sensors, the
  commands and the UI are the same, there is no dryer. Simulated as above.
* **E-stop gate**: ``webgui.ace-enable`` (``halui.machine.is-on``). FALSE
  stops the unit (AMS: ``HALT``; ACE: stop every slot), aborts a running
  change (the NGC gets ``ace-error``) and refuses every move until it is
  TRUE again; an AMS also checks it in :meth:`AmsClient._guard`. A HAL
  generated before the pin existed has no ``ace-enable`` signal: the unit
  then moves as before, with a warning to regenerate the machine.
* **Buffer** (AMS, ``buffer_sensor`` / ``buffer_input``): after a load the
  node follows the buffer (``FOLLOW``) instead of letting the motor go. It
  feeds only while the buffer asks for filament, so a paused or finished
  print needs nothing stopped; the buffer staying under tension past
  ``buffer_limit`` (a jam, the spool ran out) stops it and pauses the
  print. Following starts again after an E-stop reset and a reconnect.
* **Commands**: a tool change is ``M640 P<slot>`` (from the UI it goes
  through MDI, so the motion half runs too); console: ``T<n>`` /
  ``ACE_CHANGE_TOOL TOOL=<n>`` (-> ``M640``), ``ACE_FEED`` / ``ACE_RETRACT
  INDEX= LENGTH= SPEED=``, ``ACE_START_DRYING TEMP= DURATION=``,
  ``ACE_STOP_DRYING``; the steps of a change one by one (the M-codes'
  operations, :meth:`AceService.run_op`): ``ACE_LOAD INDEX=`` (M642),
  ``ACE_UNLOAD`` (M641), ``ACE_FEED_TO_SENSOR INDEX=`` (M643),
  ``ACE_ASSIST ON=1|0`` (M644). Python macros call the same (``m.ams``).
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core import ace_contract as contract
from core.atomic_json import atomic_write_json
from core.secret_file import DATA_DIR
from exceptions import BadRequestError, ConflictError, ServiceUnavailableError
from models.AceModels import AceDryerResponse, AceSlotResponse, AceStateResponse
from models.machineconfig.HardwareJsonModels import Ace
from services.HalPinService import HalPinService

from .ace import AceClient, AceError, AceTimeout, AceUnavailable
from .ace.transport import AceTransport
from .ams import AmsClient
from .AceChanger import AceChangeError, AceChanger

logger = logging.getLogger("backend.filament.ace_service")

SIM_ENV = "LINUXCNC_UI_ACE_SIM"
STATE_ENV = "LINUXCNC_UI_ACE_STATE"
DEFAULT_STATE_FILE = DATA_DIR / "ace_state.json"
POLL_S = 0.05
_PARAM = re.compile(r"([A-Za-z_]+)\s*=\s*([-+]?(?:\d+\.?\d*|\.\d+))")
#: console word -> (operation, needs INDEX=); ``ACE_ASSIST ON=1|0``
_OP_COMMANDS = {
    "ACE_LOAD": (contract.OP_LOAD, True),
    "ACE_UNLOAD": (contract.OP_UNLOAD, False),
    "ACE_FEED_TO_SENSOR": (contract.OP_FEED, True),
    "ACE_ASSIST": (contract.OP_ASSIST, False),
}
_TOOL = re.compile(r"^\s*T\s*(\d+)\s*$", re.IGNORECASE)


@dataclass
class AcePins:
    request: Any
    slot: Any
    done: Any
    error: Any
    current: Any
    #: ``webgui.ace-op``: the operation (``contract.OP_*``); None: always a change
    op: Any = None
    #: ``webgui.ace-enable``; None: no gate (tests, no HAL)
    enable: Any = None


class AceService(HalPinService):
    def __init__(
        self,
        *,
        transport_factory: Callable[[Ace], AceTransport] | None = None,
        sensor: Callable[[str], bool | None] | None = None,
        pins: AcePins | None = None,
        config: Ace | None = None,
        state_file: Path | None = None,
        poll_s: float = POLL_S,
        enable_linked: Callable[[], bool] | None = None,
        pause: Callable[[], None] | None = None,
    ) -> None:
        self.config = config
        self._pins = pins
        self._transport_factory = transport_factory
        self._sensor = sensor
        self._state_file = Path(state_file or os.environ.get(STATE_ENV) or DEFAULT_STATE_FILE)
        self._poll_s = poll_s
        self._enable_linked = enable_linked
        self._linked: bool | None = None
        self._pause = pause
        #: the machine is out of E-stop and on (``webgui.ace-enable``)
        self.enabled = True
        self.client: AceClient | AmsClient | None = None
        self.changer: AceChanger | None = None
        self._sim: Any = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._watch: asyncio.Task[None] | None = None
        self._job: asyncio.Task[Any] | None = None
        self.last_error = ""

    # -- HAL --------------------------------------------------------------- #

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    def preload_hal_pins(self) -> None:
        if self.config is None:
            from models.machineconfig.HardwareRecords import HardwareRecords
            from services.machine.HardwareConfigService import HardwareConfigService

            self.config = HardwareRecords.ace(HardwareConfigService().load_payload())
        if self.config is None or self._pins is not None:
            return
        from dtos.pins.HalPin import HalDataType
        from dtos.pins.ReadOnlyDynamicHalPin import ReadOnlyDynamicHalPin
        from dtos.pins.ReadWriteDynamicHalPin import ReadWriteDynamicHalPin

        self._pins = AcePins(
            request=ReadOnlyDynamicHalPin(contract.PIN_REQUEST, HalDataType.BIT, "ACE: the tool change asks (M640)"),
            slot=ReadOnlyDynamicHalPin(contract.PIN_SLOT, HalDataType.FLOAT, "ACE: the slot to load (-1 unload)"),
            done=ReadWriteDynamicHalPin(contract.PIN_DONE, HalDataType.BIT, "ACE: the hand-over finished"),
            error=ReadWriteDynamicHalPin(contract.PIN_ERROR, HalDataType.BIT, "ACE: ... and failed"),
            current=ReadWriteDynamicHalPin(contract.PIN_CURRENT, HalDataType.FLOAT,
                                           "ACE: the loaded slot (-1 none, -2 unknown)"),
            op=ReadOnlyDynamicHalPin(contract.PIN_OP, HalDataType.FLOAT,
                                     "ACE: the operation (0 change, 1 unload, 2 load, 3 feed, 4 assist)"),
            enable=ReadOnlyDynamicHalPin(contract.PIN_ENABLE, HalDataType.BIT,
                                         "ACE: the unit may move (out of E-stop, machine on)"),
        )

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    def apply_initial(self) -> None:
        if self._pins is None:
            return
        self._write(self._pins.done, False)
        self._write(self._pins.error, False)
        self._write(self._pins.current, float(self._stored_slot()))

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    @staticmethod
    def _write(pin: Any, value: Any) -> None:
        try:
            pin.set_value(value)
        except Exception as exc:  # noqa: BLE001 - a missing HAL must not stop the backend
            logger.warning("ACE: HAL write failed: %s", exc)

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    @staticmethod
    def _read(pin: Any) -> Any:
        try:
            return pin.get_value()
        except Exception as exc:  # noqa: BLE001
            logger.debug("ACE: HAL read failed: %s", exc)
            return None

    # -- lifecycle ------------------------------------------------------- #

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    @property
    def is_ams(self) -> bool:
        """``[ams]`` (a Remora AMS node) rather than ``[ace]``."""
        return getattr(self.config, "ams", None) is not None

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    @property
    def label(self) -> str:
        """``ACE`` or ``AMS``, for messages."""
        return "AMS" if self.is_ams else "ACE"

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    @property
    def slot_count(self) -> int:
        ams = getattr(self.config, "ams", None)
        return len(ams.slots) if ams is not None else 4

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    @property
    def configured(self) -> bool:
        return self.config is not None

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    async def start(self) -> None:
        if self.config is None or self.client is not None:
            return
        self._loop = asyncio.get_running_loop()
        transport = self._make_transport(self.config)
        if self.is_ams:
            self.client = AmsClient(transport, self.config, on_connection=self._on_connection,
                                    on_event=self._on_node_event)
        else:
            self.client = AceClient(transport, on_connection=self._on_connection)
        self.changer = AceChanger(self.client, self.config, self._sensor or self._default_sensor,
                                  on_slot=self._on_slot)
        self.changer.set_current(self._stored_slot())
        self.client.start()
        self._watch = self._loop.create_task(self._watch_loop(), name="ace-handshake")
        logger.info("%s: started (%s)", self.label, "simulated" if self._sim is not None else self.config.serial)

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    async def stop(self) -> None:
        for task in (self._watch, self._job):
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
        self._watch = self._job = None
        if self.client is not None:
            await self.client.stop()
        self.client = None

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    def _make_transport(self, config: Ace) -> AceTransport:
        if self._transport_factory is not None:
            return self._transport_factory(config)
        from hardware import HAS_HAL

        if os.environ.get(SIM_ENV, "").lower() in ("1", "true", "yes") or not HAS_HAL:
            if config.ams is not None:
                from .ams.sim import SimulatedAmsNode

                self._sim = SimulatedAmsNode(config)
            else:
                from .ace.sim import SimulatedAce

                self._sim = SimulatedAce()
            return self._sim
        from .ace.transport import SerialTransport

        if config.ams is not None:
            return SerialTransport(config.serial, config.ams.baud)
        return SerialTransport(config.serial)

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    def _default_sensor(self, name: str) -> bool | None:
        if self._sim is not None and self.config is not None:
            # the simulated filament path: toolhead at the bowden end, hub 50 mm out
            if name == self.config.toolhead_sensor:
                return bool(self._sim.filament_at(self.config.bowden_length))
            if name == self.config.hub_sensor:
                return bool(self._sim.filament_at(50.0))
        from services.io.IoService import get_io_service

        return get_io_service().input_value(name)

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    def _on_connection(self, connected: bool) -> None:
        if connected:
            self.last_error = ""
            if self.changer is not None:
                self.changer.reconcile()
            self._spawn(self._resume_follow())
        elif self.client is not None:
            self.last_error = f"{self.label} not connected: {self.client.last_error or 'no link'}"

    # -- the loaded slot --------------------------------------------------- #

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    def _stored_slot(self) -> int:
        try:
            value = int(json.loads(self._state_file.read_text(encoding="utf-8")).get("current_slot", contract.NO_SLOT))
        except (OSError, ValueError, AttributeError):
            return contract.NO_SLOT
        valid = (contract.NO_SLOT, contract.UNKNOWN_SLOT, *range(self.slot_count))
        return value if value in valid else contract.NO_SLOT

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    def _on_slot(self, slot: int) -> None:
        if self._pins is not None:
            self._write(self._pins.current, float(slot))
        try:
            atomic_write_json(self._state_file, {"current_slot": slot})
        except OSError as exc:
            logger.warning("ACE: could not store the loaded slot: %s", exc)

    # -- the hand-over ----------------------------------------------------- #

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    async def _watch_loop(self) -> None:
        was_requested = False
        while True:
            await asyncio.sleep(self._poll_s)
            if self._pins is None:
                continue
            enabled = self._read_enable()
            if enabled != self.enabled:
                await self._set_enabled(enabled)
            requested = bool(self._read(self._pins.request))
            if requested and not was_requested and (self._job is None or self._job.done()):
                slot_value = self._read(self._pins.slot)
                slot = round(float(slot_value)) if slot_value is not None else contract.NO_SLOT
                op_value = self._read(self._pins.op) if self._pins.op is not None else None
                op = round(float(op_value)) if op_value is not None else contract.OP_CHANGE
                self._job = asyncio.get_running_loop().create_task(self._serve(slot, op), name="ace-change")
            elif not requested and was_requested:
                self._write(self._pins.done, False)
                self._write(self._pins.error, False)
            was_requested = requested

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    async def _serve(self, slot: int, op: int = contract.OP_CHANGE) -> None:
        """Run one operation for the NGC and answer it."""
        assert self._pins is not None
        error = await self._run_op(op, slot)
        self._write(self._pins.error, bool(error))
        self._write(self._pins.done, True)

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    async def _run_op(self, op: int, slot: int) -> str:
        """One operation, the same for the M-codes, macros and the console:
        the error text ("" when it worked), also on the console."""
        assert self.changer is not None
        try:
            await self._operate(op, slot)
            self.last_error = ""
            return ""
        except AceChangeError as exc:
            self.last_error = f"{self.label}: {exc}"
        except asyncio.CancelledError:
            if self.enabled:
                raise
            self.last_error = f"{self.label}: aborted by the E-stop"
            self.changer.reconcile()
        except Exception as exc:
            self.last_error = f"{self.label}: unexpected error: {exc}"
            logger.exception("ACE operation failed")
        self._console(self.last_error, error=True)
        return self.last_error

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    async def _operate(self, op: int, slot: int) -> None:
        assert self.changer is not None
        changer, last = self.changer, self.slot_count - 1
        if not self.enabled:
            raise AceChangeError("the machine is in E-stop or off")
        if op == contract.OP_CHANGE:
            if not 0 <= slot <= last and slot != contract.NO_SLOT:
                raise AceChangeError(f"M640 P{slot}: the slot is 0-{last} (or -1 to unload)")
            await changer.change(slot)
        elif op == contract.OP_UNLOAD:
            await changer.change(contract.NO_SLOT)
        elif op in (contract.OP_LOAD, contract.OP_FEED):
            if not 0 <= slot <= last:
                raise AceChangeError(f"the slot is 0-{last}, got {slot}")
            if op == contract.OP_FEED:
                await changer.feed_to_sensor(slot)
            elif changer.current >= 0 and changer.current != slot:
                raise AceChangeError(f"T{changer.current} is loaded: unload it first (M641)")
            else:
                await changer.change(slot)
        elif op == contract.OP_ASSIST:
            await changer.assist(slot > 0)
        else:
            raise AceChangeError(f"unknown operation {op}")

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    async def run_op(self, op: int, slot: int = contract.NO_SLOT) -> None:
        """An operation for a macro or the console (not the NGC): runs as the
        job, so the E-stop aborts it and nothing else starts meanwhile."""
        self._ready_client()
        assert self._loop is not None
        job = self._loop.create_task(self._run_op(op, slot), name="ace-op")
        self._job = job
        error = await job
        if error:
            raise ConflictError(error)

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    def run_op_blocking(self, op: int, slot: int = contract.NO_SLOT, timeout: float = 900.0) -> None:
        """:meth:`run_op` from a worker thread (macros, the console)."""
        self._run_from_thread(self.run_op(op, slot), timeout=timeout)

    # -- the E-stop gate ----------------------------------------------------- #

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    def _read_enable(self) -> bool:
        """``webgui.ace-enable``; True without the pin or its net (old HAL)."""
        if self._pins is None or self._pins.enable is None:
            return True
        if self._linked is None:
            self._linked = (self._enable_linked or self._default_enable_linked)()
            if not self._linked:
                logger.warning("%s: no E-stop gate in HAL (no 'ace-enable' signal): regenerate the machine "
                               "so the unit stops in E-stop", self.label)
        if not self._linked:
            return True
        return bool(self._read(self._pins.enable))

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    @staticmethod
    def _default_enable_linked() -> bool:
        from hardware.Connection import read_hal_pin

        return read_hal_pin(contract.PIN_ENABLE) is not None

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    async def _set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        if enabled:
            logger.info("%s: enabled (out of E-stop)", self.label)
            await self._resume_follow()
            return
        logger.warning("%s: E-stop: stopping the unit", self.label)
        if self._job is not None and not self._job.done():
            self._job.cancel()
        client = self.client
        if isinstance(client, AmsClient):
            await client.set_enabled(False)
        elif client is not None and client.connected:
            for index in range(self.slot_count):
                for stop in (client.stop_feed, client.stop_unwind):
                    with contextlib.suppress(AceError, AceTimeout, AceUnavailable):
                        await stop(index)

    # -- the buffer ------------------------------------------------------------ #

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    async def _resume_follow(self) -> None:
        """Out of E-stop / reconnected: the AMS follows the buffer for the loaded slot again."""
        client = self.client
        if not isinstance(client, AmsClient):
            return
        await client.set_enabled(self.enabled)
        current = self.changer.current if self.changer is not None else contract.NO_SLOT
        if not (self.enabled and client.connected and client.has_buffer and current >= 0) or self.changing:
            return
        try:
            await client.start_follow(current)
            logger.info("AMS: following the buffer for T%d", current)
        except (AceError, AceTimeout, AceUnavailable, ValueError) as exc:
            logger.warning("AMS: could not follow the buffer for T%d: %s", current, exc)

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    def _on_node_event(self, kind: str, fields: tuple[str, ...]) -> None:
        if kind == "follow" and len(fields) >= 2 and fields[1] == "limit":
            ams = self.config.ams if self.config is not None else None
            limit = ams.buffer_limit if ams is not None else 0.0
            self.last_error = (f"AMS: T{fields[0]}: the buffer stayed under tension for "
                               f"{limit:g} mm: a jam or the spool ran out. "
                               "The print is paused; fix it, then Resume")
            self._console(self.last_error, error=True)
            self._pause_print()

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    def _pause_print(self) -> None:
        # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
        def run() -> None:
            try:
                if self._pause is not None:
                    self._pause()
                    return
                from services.program.ProgramService import get_program_lifecycle_service

                get_program_lifecycle_service().pause_program()
            except Exception as exc:  # noqa: BLE001 - nothing running to pause
                logger.warning("AMS: pausing the print failed: %s", exc)

        if self._loop is not None:
            self._loop.run_in_executor(None, run)
        else:
            run()

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    def _spawn(self, coro: Any) -> None:
        if self._loop is None:
            coro.close()
            return
        self._loop.create_task(coro)

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    @staticmethod
    def _console(text: str, error: bool = False) -> None:
        try:
            from services.machine.ConsoleLogger import LogLevel, get_console_logger

            get_console_logger().log_event(text, level=LogLevel.ERROR if error else LogLevel.INFO, source="ACE")
        except Exception:  # noqa: BLE001 - logging must not break the change
            logger.info(text)

    # -- state ------------------------------------------------------------ #

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    @property
    def changing(self) -> bool:
        return self._job is not None and not self._job.done()

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    def state(self) -> AceStateResponse:
        if self.config is None:
            return AceStateResponse(configured=False)
        client, changer = self.client, self.changer
        ams = client if isinstance(client, AmsClient) else None
        status = client.status if client is not None else None
        info = client.info if client is not None else None

        # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
        def sensor(name: str | None) -> bool | None:
            if not name or changer is None:
                return None
            try:
                return (self._sensor or self._default_sensor)(name)
            except Exception as exc:  # noqa: BLE001
                logger.debug("ACE: sensor %r read failed: %s", name, exc)
                return None

        return AceStateResponse(
            configured=True,
            kind="ams" if self.is_ams else "ace",
            slot_count=self.slot_count,
            has_dryer=not self.is_ams,
            connected=bool(client is not None and client.connected),
            model=info.model if info else "",
            firmware=info.firmware if info else "",
            status=status.status if status else "",
            action=status.action if status else "",
            temp=status.temp if status else None,
            slots=[AceSlotResponse(index=s.index, status=s.status, type=s.type, brand=s.brand, sku=s.sku,
                                   color=list(s.color) if s.color else None, rfid=s.rfid)
                   for s in (status.slots if status else ())],
            dryer=(AceDryerResponse(drying=status.dryer.drying, target_temp=status.dryer.target_temp,
                                    remain_min=status.dryer.remain_min, duration_min=status.dryer.duration_min)
                   if status else None),
            current_slot=changer.current if changer is not None else self._stored_slot(),
            changing=self.changing,
            step=changer.step if changer is not None else "",
            toolhead_sensor=sensor(self.config.toolhead_sensor),
            hub_sensor=sensor(self.config.hub_sensor),
            last_error=self.last_error,
            enabled=self.enabled and not (ams is not None and ams.gated),
            buffer=ams.buffer_value() if ams is not None else None,
            following=ams.following is not None if ams is not None else False,
        )

    # -- commands (REST / console) ------------------------------------------- #

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    def _ready_client(self) -> AceClient:
        if self.config is None:
            raise ConflictError("This machine has no [ace] or [ams] in its profile.")
        if self.client is None or not self.client.connected:
            raise ServiceUnavailableError(f"The {self.label} is not connected ({self.last_error or 'no link'}).")
        if self.changing:
            raise ConflictError("A tool change is running.")
        if not self.enabled:
            raise ConflictError(f"The machine is in E-stop or off: the {self.label} does not move.")
        return self.client

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    async def _call(self, action: Any) -> None:
        try:
            await action
            if self.client is not None:
                await self.client.get_status()  # the answer shows the effect
        except ValueError as exc:
            raise BadRequestError(str(exc)) from None
        except (AceError, AceTimeout, AceUnavailable) as exc:
            raise ServiceUnavailableError(f"{self.label}: {exc}") from None

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    async def feed(self, index: int, length: float, speed: float) -> None:
        await self._call(self._ready_client().feed(index, length, speed))

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    async def unwind(self, index: int, length: float, speed: float) -> None:
        await self._call(self._ready_client().unwind(index, length, speed))

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    async def start_drying(self, temp: float, minutes: int) -> None:
        await self._call(self._ready_client().start_drying(temp, minutes))

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    async def stop_drying(self) -> None:
        await self._call(self._ready_client().stop_drying())

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    def set_current(self, slot: int) -> None:
        """The operator says which slot is really loaded (after handling it by hand)."""
        if self.config is None or self.changer is None:
            raise ConflictError("This machine has no [ace] or [ams] in its profile.")
        if self.changing:
            raise ConflictError("A tool change is running.")
        self.changer.set_current(slot)
        self.last_error = ""

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    def translate_mdi(self, command: str) -> str:
        """``T<n>`` / ``ACE_CHANGE_TOOL TOOL=<n>`` typed in MDI -> ``M640 P<n>``."""
        if self.config is None:
            return command
        match = _TOOL.match(command)
        if match is None and command.strip().upper().startswith("ACE_CHANGE_TOOL"):
            match = re.search(r"TOOL\s*=\s*(-?\d+)", command, re.IGNORECASE)
        return f"{contract.M_CODE} P{int(match.group(1))}" if match else command

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    def run_command(self, command: str) -> bool:
        """``ACE_FEED`` / ``ACE_RETRACT`` / ``ACE_START_DRYING`` / ``ACE_STOP_DRYING``
        typed in the console (from a worker thread): ``True`` when it was one."""
        upper = command.strip().upper()
        if not upper.startswith("ACE_") or upper.startswith("ACE_CHANGE_TOOL"):
            return False
        params = {k.upper(): float(v) for k, v in _PARAM.findall(command)}
        word = upper.split()[0]
        if word in ("ACE_FEED", "ACE_RETRACT"):
            index, length = int(params.get("INDEX", -1)), params.get("LENGTH")
            if length is None:
                raise BadRequestError(f"{word} INDEX=<0-3> LENGTH=<mm> [SPEED=<mm/s>]")
            speed = params.get("SPEED", 25.0)
            coro = self.feed(index, length, speed) if word == "ACE_FEED" else self.unwind(index, length, speed)
            text = f"{'Feeding' if word == 'ACE_FEED' else 'Winding back'} T{index}: {length:g} mm"
        elif word == "ACE_START_DRYING":
            if "TEMP" not in params or "DURATION" not in params:
                raise BadRequestError("ACE_START_DRYING TEMP=<°C> DURATION=<min>")
            coro = self.start_drying(params["TEMP"], int(params["DURATION"]))
            text = f"Drying at {params['TEMP']:g} °C for {int(params['DURATION'])} min"
        elif word == "ACE_STOP_DRYING":
            coro, text = self.stop_drying(), "Drying stopped"
        elif word in _OP_COMMANDS:
            op, needs_index = _OP_COMMANDS[word]
            if needs_index and "INDEX" not in params:
                raise BadRequestError(f"{word} INDEX=<0-{self.slot_count - 1}>")
            slot = int(params.get("ON", 1)) if op == contract.OP_ASSIST else int(params.get("INDEX", -1))
            self._run_from_thread(self.run_op(op, slot), timeout=900.0)
            self._console(f"{word} done")
            return True
        else:
            raise BadRequestError(f"Unknown ACE command {word}")
        self._run_from_thread(coro)
        self._console(text)
        return True

    # @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
    def _run_from_thread(self, coro: Any, timeout: float = 10.0) -> None:
        if self._loop is None:
            coro.close()
            raise ConflictError("This machine has no [ace] or [ams] in its profile.")
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self._loop:  # on the loop already: do not block it
            self._loop.create_task(coro)
            return
        asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout=timeout)


_service: AceService | None = None


# @intent:INT-0057 The ACE Pro is driven over its reverse-engineered framed JSON protocol with lenient parsing
def get_ace_service() -> AceService:
    global _service
    if _service is None:
        _service = AceService()
    return _service


__all__ = ["AcePins", "AceService", "get_ace_service"]
