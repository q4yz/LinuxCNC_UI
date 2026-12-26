"""Jog hardware service.

Owns every call into the LinuxCNC NML command channel for jog
control, plus the watchdog's active-jog map (``_active_jogs``).
The 500 ms keep-alive watchdog in
:mod:`axis.jog_watchdog` is pure logic — it has
no ``from hardware import …`` — and calls into this service for
state reads (``snapshot_active_jogs``) and the hardware-stop
dispatch (``stop_axis``).

A continuous jog must end whatever hangs. Its stop goes over the stop lane;
when LinuxCNC has not confirmed it after ``STOP_CONFIRM_S``, or refuses it,
the realtime guard (``JogGuard``) stops the axis in HAL, and the watchdog
repeats the stop. The guard is released only after a confirmed stop.

Public functions used by the WebSocket dispatcher in
:mod:`backend.routers.servo_thread` (and the deprecated REST
handlers, kept as a back-compat fallback):

* :func:`jog_axis` — issue a jog command, continuous or step.
* :func:`jog_stop` — stop continuous jogs on the listed axes.
* :func:`jog_keepalive` — refresh the watchdog timer.
* :func:`stop_axis` — force-stop a single axis (used by both
  :func:`jog_stop` and the watchdog).

State helpers used by the watchdog and tests:

* :func:`snapshot_active_jogs` — copy of ``_active_jogs``.
* :func:`clear_active_jogs` — drop every entry.

The dead Pydantic request / response models from the deprecated
REST endpoints (``JogCommand`` / ``JogStopCommand`` /
``JogResponse`` / ``JogStatusResponse``) were removed in this
refactor; ``grep`` confirms zero references anywhere else.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Dict, List, Optional, Set

from hardware import execute_stop_cmd, execute_sync_cmd, linuxcnc
from services.motion.JogGuard import get_jog_guard

logger = logging.getLogger("backend.axis_service")

#: How long a stop may take before HAL stops the axis.
STOP_CONFIRM_S = 0.15


# ────────────────────────────────────────────────────────────────────── #
# Module-private watchdog state                                            #
# ────────────────────────────────────────────────────────────────────── #

# ``_active_jogs`` is keyed by axis index (``0`` = X, ``1`` = Y,
# ``2`` = Z). Value is the ``time.monotonic()`` stamp of the last
# keep-alive ping. The watchdog force-stops any axis whose stamp is
# older than ``WATCHDOG_TIMEOUT_S``. Both ``jog_axis`` (which writes)
# and the watchdog (which reads + clears stale entries) acquire
# ``_active_jogs_lock`` to keep the map consistent across threads.
_active_jogs: Dict[int, float] = {}
_active_jogs_lock = threading.Lock()
# The latest press per axis: a jog command that waited is not sent, or is
# stopped again, when its press is over by then.
_claims: Dict[int, int] = {}
_claim_count = 0
# Axes whose jog or stop is on its way, counted, and axes whose stop failed.
_pending: Dict[int, int] = {}
_failed_stops: Set[int] = set()


# @intent:INT-0004 A continuous jog stops when its keep-alive is 500 ms late
def claim_jog(axes: List[int]) -> Dict[int, int]:
    """Register continuous jogs, before they are sent: a stop that overtakes
    the jog command then wins. Returns the claims for :func:`jog_axis`."""
    global _claim_count
    claims: Dict[int, int] = {}
    with _active_jogs_lock:
        for axis in axes:
            _claim_count += 1
            claims[axis] = _claims[axis] = _claim_count
            _active_jogs[axis] = time.monotonic()
            _pending[axis] = _pending.get(axis, 0) + 1
        if claims:
            get_jog_guard().arm()
    return claims


# @intent:INT-0004 A continuous jog stops when its keep-alive is 500 ms late
def _is_claimed(axis: int, claim: int) -> bool:
    with _active_jogs_lock:
        return axis in _active_jogs and _claims.get(axis) == claim


# @intent:INT-0004 A continuous jog stops when its keep-alive is 500 ms late
def _settle(axis: int, stopped: Optional[bool] = None) -> None:
    """One command for ``axis`` is over; release the guard after the last."""
    with _active_jogs_lock:
        _pending[axis] = _pending.get(axis, 1) - 1
        if _pending[axis] <= 0:
            del _pending[axis]
        if stopped is False:
            _failed_stops.add(axis)
        elif stopped:
            _failed_stops.discard(axis)
        if not (_active_jogs or _pending or _failed_stops):
            get_jog_guard().release()


# @intent:INT-0004 A continuous jog stops when its keep-alive is 500 ms late
def failed_stops() -> List[int]:
    """Axes LinuxCNC did not confirm the stop of. The watchdog tries again."""
    with _active_jogs_lock:
        return sorted(_failed_stops)


# @intent:INT-0004 A continuous jog stops when its keep-alive is 500 ms late
def _unregister_active_jog(axis: int) -> None:
    """Drop ``axis`` from the active set.

    Internal — used by :func:`jog_stop` and by the watchdog before
    :func:`stop_axis` on an expired entry.
    """
    with _active_jogs_lock:
        _active_jogs.pop(axis, None)


# @intent:INT-0004 A continuous jog stops when its keep-alive is 500 ms late
def snapshot_active_jogs() -> Dict[int, float]:
    """Return a copy of the active-jog map (axis → last-ping timestamp).

    Used by the watchdog to find expired axes. Returns a copy under
    the lock so the caller can iterate without holding it.
    """
    with _active_jogs_lock:
        return dict(_active_jogs)


# @intent:INT-0004 A continuous jog stops when its keep-alive is 500 ms late
def clear_active_jogs() -> None:
    """Drop every entry in :data:`_active_jogs`.

    Called by :func:`axis.jog_watchdog.stop_watchdog`
    so a reload never resumes a stale jog whose keep-alive trail
    was lost when the asyncio task was torn down.
    """
    with _active_jogs_lock:
        _active_jogs.clear()
        _failed_stops.clear()


# ────────────────────────────────────────────────────────────────────── #
# Hardware dispatch                                                        #
# ────────────────────────────────────────────────────────────────────── #


# @intent:INT-0004 A continuous jog stops when its keep-alive is 500 ms late
def _halt_unless_stopped(done: threading.Event) -> None:
    if not done.wait(STOP_CONFIRM_S):
        logger.error("LinuxCNC has not confirmed the jog stop: stopping in HAL.")
        with _active_jogs_lock:
            if not done.is_set():
                get_jog_guard().halt()


# @intent:INT-0004 A continuous jog stops when its keep-alive is 500 ms late
def stop_axis(axis: int) -> None:
    """Force-stop a single axis: over the stop lane, or in HAL."""
    done = threading.Event()
    with _active_jogs_lock:
        _pending[axis] = _pending.get(axis, 0) + 1
    threading.Thread(target=_halt_unless_stopped, args=(done,), name="jog-stop-check", daemon=True).start()
    try:
        s = linuxcnc.stat()
        # NML Shared Memory Flush: double-poll with a tiny delay for
        # fresh data. Same pattern the legacy router used.
        for _ in range(2):
            s.poll()
            time.sleep(0.01)
        is_teleop = s.motion_mode == getattr(linuxcnc, "TRAJ_MODE_TELEOP", 3)
        # ``joint=1`` when in FREE/JOINT mode (per-joint jogging);
        # ``joint=0`` when in TELEOP mode (Cartesian jogging).
        execute_stop_cmd("jog", 0, getattr(linuxcnc, "JOG_STOP", 0), 0 if is_teleop else 1, axis)
    except Exception:
        with _active_jogs_lock:
            get_jog_guard().halt()
        _settle(axis, stopped=False)
        raise
    finally:
        done.set()
    _settle(axis, stopped=True)


# @intent:INT-0004 A continuous jog stops when its keep-alive is 500 ms late
def jog_axis(velocities: Dict[int, float], distance: float, claims: Optional[Dict[int, int]] = None) -> None:
    """Issue a jog command. Continuous-vs-step is decided by ``distance``.
    ``claims``: from :func:`claim_jog`, for a continuous jog."""
    if distance != 0:
        joint_flag = _manual_joint_flag()
        for axis, velocity in velocities.items():
            if velocity != 0:
                execute_sync_cmd("jog", 0, getattr(linuxcnc, "JOG_INCREMENT", 2), joint_flag, axis, velocity, distance)
        return

    if claims is None:
        claims = claim_jog([axis for axis, velocity in velocities.items() if velocity != 0])
    waiting = dict(claims)
    try:
        joint_flag = _manual_joint_flag()
        for axis, claim in claims.items():
            if _is_claimed(axis, claim):
                execute_sync_cmd("jog", 0, getattr(linuxcnc, "JOG_CONTINUOUS", 1), joint_flag, axis, velocities[axis])
                if not _is_claimed(axis, claim):
                    stop_axis(axis)  # released while it was sent
            del waiting[axis]
            _settle(axis)
    except Exception:
        # It may still start: LinuxCNC can have it in its queue.
        for axis in waiting:
            _unregister_active_jog(axis)
            try:
                stop_axis(axis)
            except Exception as exc:  # noqa: BLE001 - halted in HAL, the watchdog repeats it
                logger.error("Stopping axis %s failed: %s", axis, exc)
            _settle(axis)
        raise


# @intent:INT-0004 A continuous jog stops when its keep-alive is 500 ms late
def _manual_joint_flag() -> int:
    """Manual mode; 1 = jog joints, 0 = jog axes (TELEOP)."""
    manual = getattr(linuxcnc, "MODE_MANUAL", 1)
    s = linuxcnc.stat()
    s.poll()

    # Only switch when not already MANUAL. Jogging a second axis while
    # the first is still moving used to re-send ``mode(MANUAL)``;
    # LinuxCNC processes it anyway and re-applies the trajectory mode
    # mid-motion, which motion reports as an error (the jog itself
    # still works). Same "skip if already there" rule as
    # ``_switch_to_mdi_mode``.
    if getattr(s, "task_mode", None) != manual:
        execute_sync_cmd("mode", 0.1, manual)
        # NML Shared Memory Flush: triple-poll forces Python to pull the
        # freshest status data from LinuxCNC after the mode switch.
        for _ in range(3):
            s.poll()
            time.sleep(0.01)
    return 0 if s.motion_mode == getattr(linuxcnc, "TRAJ_MODE_TELEOP", 3) else 1


# @intent:INT-0004 A continuous jog stops when its keep-alive is 500 ms late
def jog_stop(axes: List[int]) -> None:
    """Stop continuous jogs on the listed axes."""
    for axis in axes:
        _unregister_active_jog(axis)
    failure: Optional[Exception] = None
    for axis in axes:
        try:
            stop_axis(axis)
        except Exception as exc:  # noqa: BLE001 - the other axes must stop too
            failure = exc
    if failure is not None:
        raise failure


# @intent:INT-0004 A continuous jog stops when its keep-alive is 500 ms late
def jog_keepalive(axes: List[int]) -> None:
    """Refresh the watchdog timer for ``axes``."""
    now = time.monotonic()
    with _active_jogs_lock:
        for axis in axes:
            if axis in _active_jogs:
                _active_jogs[axis] = now
        if any(axis in _active_jogs for axis in axes):
            get_jog_guard().beat()


__all__ = [
    # Hardware-touching public API
    "claim_jog",
    "jog_axis",
    "jog_stop",
    "jog_keepalive",
    "stop_axis",

    # State helpers (used by the watchdog and the tests)
    "snapshot_active_jogs",
    "clear_active_jogs",
    "failed_stops",


    # Back-compat aliases
    "_active_jogs",
    "_active_jogs_lock",
]