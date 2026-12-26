"""Axis module service — :class:`AxisService` (homing facade).

This is the canonical home for the home-axis dispatch that used to
live on ``backend.services.machine_service.MachineControlService``.
The HTTP edge (``backend/modules/axis/router.py``) is a thin
wrapper around :func:`get_axis_service`; this module owns the
``MODE_MANUAL`` pre-switch and the per-axis ``home`` dispatch.

The facade stays whole — the HTTP routing was split, but the
business logic does not need to follow that split.
"""
from __future__ import annotations

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Optional, List, Dict, Any, Literal

from dtos.axis.AxisDto import AxisStateDTO
from dtos.axis.SpeedOverrideDto import SpeedOverrideDTO
from hardware.Connection import execute_sync_cmd, get_stat_channel, linuxcnc
from mappers.axis.AxisMapper import AxisMapper
from mappers.axis.SpeedOverrideMapper import SpeedOverrideMapper
from services.machine.HardwareConfigService import HardwareConfigService
from hal_service.JogService import claim_jog, jog_keepalive, jog_axis, jog_stop
from services.HalPinService import HalPinService

logger = logging.getLogger("backend.services.motion.AxisService")

_JOG_THREAD = ThreadPoolExecutor(max_workers=1, thread_name_prefix="jog")


# @intent:INT-0004 A continuous jog stops when its keep-alive is 500 ms late
def _log_failed_jog(jog: "asyncio.Future[None]") -> None:
    if not jog.cancelled() and jog.exception() is not None:
        logger.error("Jog failed: %s", jog.exception())


class AxisService(HalPinService):
    """Axis-motion facade (homing).

    The ``MODE_MANUAL`` pre-switch is the only behavioural difference
    from a naive ``execute_sync_cmd("home", 3, axis)`` — a stale
    ``MODE_AUTO`` silently swallows the home command otherwise.
    ``axis == -1`` triggers a sweep across the canonical three
    Cartesian axes (X, Y, Z); a non-``-1`` value homes a single
    axis.
    """
    def __init__(self) -> None:
        self._state_cache = None

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def preload_hal_pins(self) -> None:
        """
        Forces the factory to build the DTOs.
        This queues the pins in HalPin._pending_pins.
        Must be called at startup BEFORE HalPin.initialize_component()
        """

        if self._state_cache is not None:
            return

        config_service = HardwareConfigService()
        axes_list = config_service.get_axes()

        out = []
        for tool in axes_list:
            out.append(AxisMapper.from_dict_to_dto(tool))

        self._state_cache = out
        logging.info("Preloaded %d axes.", len(out))


    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def get_axis(self) -> List[AxisStateDTO]:
        if self._state_cache is None:
            self.preload_hal_pins()
        return self._state_cache



    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def home_all_axes(self) -> None:
        """Home all axes according to the INI file's HOME_SEQUENCE.

        Always switches to MODE_MANUAL first to ensure the command
        is accepted by LinuxCNC, mirroring the behavior of the AXIS GUI.
        """
        execute_sync_cmd("mode", 1, getattr(linuxcnc, "MODE_MANUAL", 1))
        execute_sync_cmd("teleop_enable", 1.0, 0)
        execute_sync_cmd("home", 3, -1)


    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def home_single_axes(self, axis: str) -> None:
        """Home a single axis by letter, or every axis when ``"all"``.

        The router hands us a canonical letter (``"x"``, ``"y"``,
        ``"z"``) or the ``"all"`` keyword. ``"all"`` fans out to
        :meth:`home_all_axes` so the historic ``home -1`` dispatch
        keeps working; the letter branches own the
        ``AxisState -> joint_numbers -> stepgen channel`` mapping
        the operator-facing payload needs.
        """
        # A [homing_override] routine replaces "home all" and the axes it
        # lists (Klipper's semantics): it runs on a worker thread.
        from services.motion.HomingRoutineService import get_homing_routine_service

        routine = get_homing_routine_service()
        if routine.applies_to(axis):
            routine.start()
            return
        if routine.handles(axis):
            # Z homes on the probe (a probe move, not LinuxCNC's own
            # homing), or the bed is checked before Z.
            from core.homing_routine import HomingStep

            axes = () if axis.lower() == "all" else (axis.upper(),)
            routine.start([HomingStep(kind="home", line=f"G28 {' '.join(axes)}".strip(), axes=axes)])
            return

        if axis == "all":
            self.home_all_axes()
            return

        # Clean lookup: find the specific axis DTO without a manual loop
        target_axis = next((a for a in self.get_axis() if a.id == axis), None)

        if target_axis is None:
            raise ValueError(f"Cannot home unknown axis: {axis!r}")

        execute_sync_cmd("mode", 1.0, getattr(linuxcnc, "MODE_MANUAL", 1))
        execute_sync_cmd("teleop_enable", 1.0, 0)
        # Coupled axes synchronize automatically via HOME_SEQUENCE
        execute_sync_cmd("home", 3.0, target_axis.joint_numbers[0])

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def get_speed_override(self) -> SpeedOverrideDTO:
        """Live feed override + absolute speed cap, as LinuxCNC applies them
        — the read-back for :meth:`update_settings`."""
        stat = get_stat_channel()
        if stat is None:
            return SpeedOverrideDTO()
        try:
            stat.poll()
        except (OSError, RuntimeError) as exc:
            logger.debug("stat.poll() failed (%s); speed override unknown", exc)
            return SpeedOverrideDTO()
        return SpeedOverrideMapper.from_stat(stat)

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    def update_settings(self, multiplier: float, absolute_speed_limit: int) -> None:
        execute_sync_cmd("feedrate", 0, float(multiplier))
        execute_sync_cmd("maxvel", 0, float(absolute_speed_limit) / 60.0)

    # @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
    async def dispatch_inbound(self, msg: Dict[str, Any]) -> bool:
        """
        Route an inbound axis-related JSON command.

        Args:
            msg (dict): The parsed JSON payload from the WebSocket.

        Returns:
            bool: True if the message type was recognized and handled, False otherwise.
        """
        mtype = msg.get("type")

        if mtype == "jog_keepalive":
            axes = msg.get("axes") or []
            if not isinstance(axes, list):
                logger.warning("jog_keepalive: 'axes' must be a list, got %r", type(axes))
                return True

            jog_keepalive([int(a) for a in axes])
            return True

        if mtype == "jog_axis":
            velocities = msg.get("velocities") or {}
            if not isinstance(velocities, dict):
                logger.warning("jog_axis: 'velocities' must be a dict, got %r", type(velocities))
                return True

            distance = float(msg.get("distance") or 0)
            coerced = {}
            for axis, velocity in velocities.items():
                try:
                    coerced[int(axis)] = float(velocity)
                except (TypeError, ValueError):
                    logger.warning("jog_axis: dropping bad axis/velocity pair %r=%r", axis, velocity)

            # A worker thread, as it waits for LinuxCNC — one, so jogs keep
            # their order. A continuous jog is not awaited: this socket's
            # next message is its keep-alive or its stop.
            loop = asyncio.get_running_loop()
            if distance != 0:
                await loop.run_in_executor(_JOG_THREAD, jog_axis, coerced, distance)
                return True
            claims = claim_jog([axis for axis, velocity in coerced.items() if velocity != 0])
            loop.run_in_executor(_JOG_THREAD, jog_axis, coerced, distance, claims).add_done_callback(_log_failed_jog)
            return True

        if mtype == "jog_stop":
            axes = msg.get("axes") or []
            if not isinstance(axes, list):
                logger.warning("jog_stop: 'axes' must be a list, got %r", type(axes))
                return True

            await asyncio.to_thread(jog_stop, [int(a) for a in axes])
            return True

        # Not an axis command
        return False


_axis_service: Optional[AxisService] = None


# @intent:INT-0064 Homing runs the [homing_override] routine line by line in MANUAL mode
def get_axis_service() -> AxisService:
    """Lazy module-level singleton (homing facade).

    Mirrors the historical :func:`backend.services.machine_service.get_machine_control_service`
    pattern. The instance survives across requests and resets on
    ``uvicorn --reload``.
    """
    global _axis_service
    if _axis_service is None:
        _axis_service = AxisService()
    return _axis_service


__all__ = [
    "AxisService",
    "get_axis_service",
]