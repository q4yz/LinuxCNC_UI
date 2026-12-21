"""Talking to a Remora AMS node: configuring it, moves, keep-alive, reconnects.

The same surface as :class:`..ace.AceClient` (``connected``, ``info``,
``status``, ``feed`` / ``unwind`` / ``stop_feed`` / ``wait_ready``, feed
assist), so the ACE's changer and service run an AMS unchanged; lengths
and speeds are mm and mm/s, turned into steps with each slot's
``steps_per_mm``.

* **Configuration.** On every connect (and after the node says ``! boot``)
  the slots' motors and sensors are sent and committed: the node has no
  configuration of its own. Slot ``i`` is motor ``i`` and input ``i``.
* **Keep-alive.** The node stops its motors after 1 s without a command;
  while idle ``STATUS`` goes out every :data:`KEEPALIVE_S`, which also
  keeps :attr:`AmsClient.status` fresh.
* **Retries.** A command without an answer is sent again with the same
  ``seq``: the node answers the repeat without running it twice.
* **Feed assist** is the motor let go: after a load the extruder pulls the
  filament through the slot's released drive. With a buffer
  (``buffer_sensor`` / ``buffer_input``, protocol 2) the node follows it
  instead (``FOLLOW``): it feeds as the buffer asks, and stops with
  ``! follow <i> limit`` when the buffer stays under tension (a jam, the
  spool ran out).
* **The gate.** :meth:`AmsClient.set_enabled` is the host's E-stop state
  (``webgui.ace-enable``): off sends ``HALT`` and every move is refused
  until it is on again; the node's own ``GATE`` input (``enable_input``)
  refuses them too. Every move goes through :meth:`AmsClient._guard`.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from typing import Any

from ..ace.client import AceError, AceTimeout, AceUnavailable
from ..ace.models import AceInfo, AceStatus, DryerStatus, SlotStatus
from ..ace.transport import AceTransport
from io_board.protocol import (
    FLAG_DIR_INVERT,
    FLAG_ENABLE_HIGH,
    FLAG_INPUT_INVERT,
    MIN_PROTOCOL_VERSION,
    PROTOCOL_VERSION,
    AmsStatus,
    encode_line,
    parse_line,
    pin_flags,
)

logger = logging.getLogger("backend.filament.ams")

REQUEST_TIMEOUT_S = 0.5
#: Sends of one command before it counts as unanswered.
REQUEST_TRIES = 3
#: Idle poll (the node's watchdog is 1 s).
KEEPALIVE_S = 0.25
RECONNECT_S = 2.0
MAX_LENGTH_MM = 3000.0
MAX_SPEED_MM_S = 200.0
#: the node input / analog channel the buffer is configured on
BUFFER_INPUT = 8
BUFFER_ADC = 0


class AmsError(AceError):
    """The node answered ``err <code> <text>``."""

    def __init__(self, command: str, code: str, text: str) -> None:
        RuntimeError.__init__(self, f"AMS {command}: {code} ({text})" if text else f"AMS {command}: {code}")
        self.method, self.code, self.msg = command, code, text


class AmsGated(AmsError):
    """A move while the machine is in E-stop (the host gate or the node's ``GATE``)."""

    def __init__(self, command: str, text: str) -> None:
        super().__init__(command, "gate", text)


# @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
def _slot_config(config: Any) -> list[Any]:
    return list(config.ams.slots) if config is not None and config.ams is not None else []


# @intent-file:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
class AmsClient:
    def __init__(
        self,
        transport: AceTransport,
        config: Any,
        *,
        request_timeout: float = REQUEST_TIMEOUT_S,
        keepalive_s: float = KEEPALIVE_S,
        reconnect_s: float = RECONNECT_S,
        on_connection: Callable[[bool], None] | None = None,
        on_event: Callable[[str, tuple[str, ...]], None] | None = None,
    ) -> None:
        self._transport = transport
        self.config = config
        self._slots = _slot_config(config)
        self._request_timeout = request_timeout
        self._keepalive_s = keepalive_s
        self._reconnect_s = reconnect_s
        self._on_connection = on_connection
        self._on_event = on_event
        self._lock = asyncio.Lock()
        self._seq = 0
        self._pending: tuple[int, asyncio.Future[Any]] | None = None
        self._buffer = b""
        self._task: asyncio.Task[None] | None = None
        self._last_sent = 0.0
        self._connected = asyncio.Event()
        self._link = False
        self._rebooted = False
        #: per motor: "feeding" / "unwinding" while its move runs
        self._actions: dict[int, str] = {}
        self.info: AceInfo | None = None
        self.status: AceStatus | None = None
        self.node: AmsStatus | None = None
        self.board = ""
        self.protocol = 0
        self.last_error = ""
        #: the host's gate (``webgui.ace-enable``); off: nothing moves
        self.enabled = True
        #: the slot the node follows the buffer for (``FOLLOW``), else None
        self.following: int | None = None
        #: the last ``! follow <i> limit``: the buffer stayed under tension
        self.follow_limit: int | None = None

    # -- lifecycle ------------------------------------------------------- #

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    @property
    def connected(self) -> bool:
        return self._connected.is_set()

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._run(), name="ams-client")

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        if self._link:
            with contextlib.suppress(Exception):
                await self.command("HALT")
        await self._disconnect("stopped")

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def wait_connected(self, timeout: float) -> bool:
        try:
            await asyncio.wait_for(self._connected.wait(), timeout)
            return True
        except asyncio.TimeoutError:
            return False

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def _run(self) -> None:
        while True:
            try:
                await self._transport.open()
                self._buffer = b""
                reader = asyncio.create_task(self._read_loop())
                try:
                    self._link = True
                    await self._configure()
                    self._set_connected(True)
                    await self._keepalive_loop(reader)
                finally:
                    reader.cancel()
                    with contextlib.suppress(asyncio.CancelledError, OSError):
                        await reader
            except asyncio.CancelledError:
                raise
            except (OSError, ValueError, AceTimeout, AceUnavailable, AceError) as exc:
                self.last_error = str(exc) or type(exc).__name__
                logger.warning("AMS link lost: %s", self.last_error)
            await self._disconnect(self.last_error or "disconnected")
            await asyncio.sleep(self._reconnect_s)

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def _configure(self) -> None:
        """HELLO, then the slots' motors and sensors, committed."""
        hello = await self.command("HELLO")
        if len(hello) < 3 or hello[0] != "ams":
            raise AmsError("HELLO", "protocol", f"not an AMS node: {' '.join(hello)}")
        version = int(hello[1])
        if not MIN_PROTOCOL_VERSION <= version <= PROTOCOL_VERSION:
            raise AmsError("HELLO", "protocol", f"node protocol {version}, the host speaks "
                                                f"{MIN_PROTOCOL_VERSION}-{PROTOCOL_VERSION}")
        ams = self.config.ams
        if version < 2 and (ams.enable_input or ams.has_buffer):
            raise AmsError("HELLO", "protocol", f"node protocol {version}: enable_input and the buffer need "
                                                "protocol 2, update the AMS firmware")
        self.board, self.protocol = hello[2], version
        await self.command("CLEAR")
        for slot in self._slots:
            step, _, _ = pin_flags(slot.step_pin)
            direction, dir_invert, _ = pin_flags(slot.dir_pin)
            flags = FLAG_DIR_INVERT if dir_invert else 0
            enable = "-"
            if slot.enable_pin:
                enable, active_low, _ = pin_flags(slot.enable_pin)
                flags |= 0 if active_low else FLAG_ENABLE_HIGH
            await self.command(f"MOTOR {slot.index} {step} {direction} {enable} {flags}")
            if slot.sensor_pin:
                pin, invert, pull = pin_flags(slot.sensor_pin)
                await self.command(f"INPUT {slot.index} {pin} {(FLAG_INPUT_INVERT if invert else 0) | pull << 1}")
        if ams.enable_input:
            pin, invert, pull = pin_flags(ams.enable_input)
            await self.command(f"GATE {pin} {(FLAG_INPUT_INVERT if invert else 0) | pull << 1}")
        if ams.buffer_sensor:
            await self.command(f"ADC {BUFFER_ADC} {pin_flags(ams.buffer_sensor)[0]}")
        if ams.buffer_input:
            pin, invert, pull = pin_flags(ams.buffer_input)
            await self.command(f"INPUT {BUFFER_INPUT} {pin} {(FLAG_INPUT_INVERT if invert else 0) | pull << 1}")
        await self.command("COMMIT")
        self._rebooted = False
        self._actions.clear()
        self.following = None
        if not self.enabled:
            await self.command("HALT")
        self.info = AceInfo(model="Remora AMS", firmware=f"{self.board} (protocol {version})",
                            boot_firmware="", slots=len(self._slots))
        await self.get_status()
        logger.info("AMS connected: %s, %d slots", self.board, len(self._slots))

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    def _set_connected(self, connected: bool) -> None:
        was = self._connected.is_set()
        if connected:
            self._connected.set()
        else:
            self._connected.clear()
        if was != connected and self._on_connection is not None:
            self._on_connection(connected)

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def _disconnect(self, why: str) -> None:
        self._link = False
        self._set_connected(False)
        if self._pending is not None and not self._pending[1].done():
            self._pending[1].set_exception(AceUnavailable(why))
        self._pending = None
        with contextlib.suppress(OSError):
            await self._transport.close()

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def _read_loop(self) -> None:
        while True:
            data = await self._transport.read()  # OSError ends the link
            if not data:
                continue
            self._buffer += data
            while b"\n" in self._buffer:
                raw, self._buffer = self._buffer.split(b"\n", 1)
                self._received(raw.decode("ascii", "replace"))
            if len(self._buffer) > 512:
                self._buffer = b""

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    def _received(self, raw: str) -> None:
        line = parse_line(raw)
        if line is None:
            if raw.strip():
                logger.debug("AMS: ignored line %r", raw)
            return
        if line.seq is None:
            if line.kind == "boot":
                # a reset: the configuration is gone; reconnect configures it again
                logger.warning("AMS node restarted (%s)", " ".join(line.fields))
                self._rebooted = True
            elif line.kind == "safe":
                self.last_error = "the AMS node stopped its motors: the host was silent for 1 s"
                logger.warning("AMS: %s", self.last_error)
                self.following = None
            elif line.kind == "gated":
                logger.warning("AMS: the enable input is off (E-stop): motors stopped")
                self.following = None
            elif line.kind == "ungated":
                logger.info("AMS: the enable input is on again")
            elif line.kind == "follow" and len(line.fields) >= 2 and line.fields[1] == "limit":
                with contextlib.suppress(ValueError):
                    self.follow_limit = int(line.fields[0])
                self.following = None
                logger.warning("AMS: slot %s: the buffer stayed under tension (jam or runout)", line.fields[0])
            if self._on_event is not None:
                self._on_event(line.kind, line.fields)
            return
        if self._pending is not None and self._pending[0] == line.seq and not self._pending[1].done():
            self._pending[1].set_result(line)

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def _keepalive_loop(self, reader: asyncio.Task[None]) -> None:
        while True:
            await asyncio.sleep(min(0.05, self._keepalive_s / 4))
            if reader.done():
                reader.result()  # re-raise the read error
                raise AceUnavailable("reader stopped")
            if self._rebooted:
                raise AceUnavailable("the AMS node restarted")
            if time.monotonic() - self._last_sent < self._keepalive_s or self._lock.locked():
                continue
            await self.get_status()

    # -- commands ------------------------------------------------------------ #

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def command(self, command: str) -> tuple[str, ...]:
        """Send one command, return the values of its ``ok``."""
        async with self._lock:
            if not self._link:
                raise AceUnavailable(self.last_error or "not connected")
            self._seq = (self._seq + 1) & 255
            seq = self._seq
            frame = encode_line(seq, command)
            word = command.split()[0]
            try:
                for _ in range(REQUEST_TRIES):
                    future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
                    self._pending = (seq, future)
                    await self._transport.write(frame)
                    self._last_sent = time.monotonic()
                    try:
                        line = await asyncio.wait_for(future, self._request_timeout)
                        break
                    except asyncio.TimeoutError:
                        continue
                else:
                    raise AceTimeout(f"AMS {word}: no answer")
            finally:
                self._pending = None
        if line.kind == "err":
            code = line.fields[0] if line.fields else "?"
            raise AmsError(word, code, " ".join(line.fields[1:]))
        return line.fields

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    def _slot(self, index: int) -> Any:
        for slot in self._slots:
            if slot.index == index:
                return slot
        raise ValueError(f"slot must be 0..{len(self._slots) - 1}, got {index!r}")

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    @staticmethod
    def _check(length: float, speed: float) -> None:
        if not 0 < length <= MAX_LENGTH_MM:
            raise ValueError(f"length must be 0 < length <= {MAX_LENGTH_MM:g} mm, got {length!r}")
        if not 0 < speed <= MAX_SPEED_MM_S:
            raise ValueError(f"speed must be 0 < speed <= {MAX_SPEED_MM_S:g} mm/s, got {speed!r}")

    # -- the gate ------------------------------------------------------------ #

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    @property
    def gated(self) -> bool:
        """Nothing may move: the host gate is off or the node's ``GATE`` input is."""
        return not self.enabled or (self.node is not None and self.node.gated)

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    def _guard(self, command: str) -> None:
        """The one check every move passes (``MOVE``, ``FOLLOW``)."""
        if not self.enabled:
            raise AmsGated(command, "the machine is in E-stop or off")
        if self.node is not None and self.node.gated:
            raise AmsGated(command, "the AMS enable input is off (E-stop)")

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def set_enabled(self, enabled: bool) -> None:
        """The host's E-stop state; off halts the node at once."""
        was, self.enabled = self.enabled, enabled
        if enabled or not was:
            return
        self.following = None
        self._actions.clear()
        if self._link:
            try:
                await self.command("HALT")
            except (AceError, AceTimeout, AceUnavailable) as exc:
                logger.warning("AMS: HALT on E-stop failed: %s", exc)

    # -- the buffer ------------------------------------------------------------ #

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    @property
    def has_buffer(self) -> bool:
        return bool(self.config is not None and self.config.ams is not None and self.config.ams.has_buffer)

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    def follow_command(self, index: int) -> str:
        """``FOLLOW`` for slot ``index`` from the ``[ams] buffer_*`` settings."""
        ams, slot = self.config.ams, self._slot(index)
        if ams.buffer_sensor:
            source = f"A{BUFFER_ADC}"
            setpoint = round(ams.buffer_neutral * 10000)
            band = round((ams.buffer_tension - ams.buffer_neutral) * 10000)
        else:
            source, setpoint, band = f"I{BUFFER_INPUT}", 0, 1
        speed = max(1, round(ams.buffer_speed * slot.steps_per_mm))
        accel = round(ams.accel * slot.steps_per_mm)
        limit = round(ams.buffer_limit * slot.steps_per_mm)
        return f"FOLLOW {index} {source} {setpoint} {band} {speed} {accel} {limit}"

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def start_follow(self, index: int) -> None:
        """The node feeds slot ``index`` as the buffer asks."""
        if not self.has_buffer:
            raise AmsError("FOLLOW", "config", "no buffer_sensor / buffer_input in [ams]")
        self._guard("FOLLOW")
        await self.command(self.follow_command(index))
        self.following, self.follow_limit = index, None

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def stop_follow(self) -> None:
        index, self.following = self.following, None
        if index is not None and self._link:
            await self.command(f"FOLLOW {index} 0")

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    def buffer_value(self) -> float | bool | None:
        """The buffer sensor now: 0 ... 1 (analog) or on / off (digital)."""
        if self.node is None or not self.has_buffer:
            return None
        if self.config.ams.buffer_sensor:
            return self.node.analog.get(BUFFER_ADC)
        return self.node.input(BUFFER_INPUT)

    # -- status ------------------------------------------------------------ #

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def get_status(self) -> AceStatus:
        node = AmsStatus.parse(await self.command("STATUS"))
        self.node = node
        if self.following is not None and self.following < len(node.motors) \
                and not node.motors[self.following].following:
            if node.motors[self.following].limit_hit:
                self.follow_limit = self.following
            self.following = None  # ended on the node (gate, watchdog, limit)
        moving = [i for i, m in enumerate(node.motors) if m.moving]
        for index in list(self._actions):
            if index not in moving:
                del self._actions[index]
        slots = []
        for slot in self._slots:
            if slot.sensor_pin:
                state = "ready" if node.input(slot.index) else "empty"
            else:
                state = "ready"  # no sensor: assumed loaded, the toolhead sensor decides
            slots.append(SlotStatus(index=slot.index, status=state))
        action = next(iter(self._actions.values()), "moving") if moving else ""
        self.status = AceStatus(
            status="busy" if moving else "ready", action=action, temp=None, fan_speed=None,
            feed_assist_count=0, dryer=DryerStatus("stop"), slots=tuple(slots),
            raw={"state": node.state, "positions": [m.position for m in node.motors],
                 "analog": dict(node.analog), "following": self.following, "gated": self.gated},
        )
        return self.status

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    def input_value(self, index: int) -> bool | None:
        return self.node.input(index) if self.node is not None else None

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def _move(self, index: int, length: float, speed: float, action: str) -> None:
        slot = self._slot(index)
        self._check(abs(length), speed)
        self._guard("MOVE")
        if self.following == index:
            await self.stop_follow()
        accel = self.config.ams.accel
        steps = round(length * slot.steps_per_mm)
        rate = max(1, round(speed * slot.steps_per_mm))
        await self.command(f"MOVE {index} {steps} {rate} {round(accel * slot.steps_per_mm)}")
        self._actions[index] = action

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def feed(self, index: int, length: float, speed: float) -> None:
        await self._move(index, length, speed, "feeding")

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def unwind(self, index: int, length: float, speed: float, mode: int = 0) -> None:
        await self._move(index, -length, speed, "unwinding")

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def update_feed_speed(self, index: int, speed: float) -> None:
        raise AmsError("update_feed_speed", "unsupported", "an AMS move keeps its speed")

    update_unwind_speed = update_feed_speed

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def stop_feed(self, index: int) -> None:
        self._slot(index)
        await self.command(f"STOP {index}")

    stop_unwind = stop_feed

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def start_feed_assist(self, index: int) -> None:
        """With a buffer the node follows it; without, the motor is let go and
        the extruder pulls the filament through the slot's drive."""
        self._slot(index)
        if self.has_buffer:
            await self.start_follow(index)
            return
        await self.command(f"ENABLE {index} 0")

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def stop_feed_assist(self, index: int) -> None:
        self._slot(index)
        if self.following == index:
            await self.stop_follow()

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def start_drying(self, temp_c: float, duration_min: int, fan_rpm: int = 0) -> None:
        raise AmsError("start_drying", "unsupported", "an AMS has no dryer")

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def stop_drying(self) -> None:
        raise AmsError("stop_drying", "unsupported", "an AMS has no dryer")

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    async def wait_ready(self, timeout: float, poll_s: float = 0.1) -> AceStatus:
        deadline = time.monotonic() + timeout
        while True:
            status = await self.get_status()
            if status.ready:
                return status
            if time.monotonic() >= deadline:
                raise AceTimeout(f"AMS still {status.action or 'moving'} after {timeout:.0f} s")
            await asyncio.sleep(poll_s)


__all__ = ["BUFFER_ADC", "BUFFER_INPUT", "AmsClient", "AmsError", "AmsGated"]
