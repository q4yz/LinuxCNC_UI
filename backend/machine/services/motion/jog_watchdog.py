"""Background watchdog for continuous jog safety.

Pure logic — no hardware imports. Reads active-jog state from
:mod:`hal_service.JogService` and force-stops expired
axes by calling :func:`hal_service.JogService.stop_axis`.

Mirrors the historical 500 ms keep-alive window from the legacy
``backend/routers/jog.py``. The watchdog is started by
:meth:`axis.module.AxisModule.on_load` and
stopped by :meth:`axis.module.AxisModule.on_unload`.
Because the registry may invoke ``on_unload`` more than once
under ``uvicorn --reload``, :func:`start_watchdog` and
:func:`stop_watchdog` are idempotent.

Configuration
-------------

``WATCHDOG_TIMEOUT_MS`` is a fixed safety constant — not an operator
setting. The frontend's jog keep-alive (250 ms) must stay well below it.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Optional

logger = logging.getLogger("backend.axis_service")


# Fixed safety timeout: a continuous jog whose keep-alive stops for this
# long is force-stopped.
WATCHDOG_TIMEOUT_MS = 500
WATCHDOG_TIMEOUT_S = WATCHDOG_TIMEOUT_MS / 1000.0
DEFAULT_WATCHDOG_TIMEOUT_MS = WATCHDOG_TIMEOUT_MS


_task: "Optional[asyncio.Task[None]]" = None
# @intent:INT-0004 A continuous jog stops when its keep-alive is 500 ms late
async def _loop() -> None:
    """Body of the watchdog task.

    Wakes every 100 ms (``asyncio.sleep(0.1)``), asks
    :mod:`hal_service.JogService` for the active-jog
    snapshot, and force-stops any axis whose last-ping stamp is
    older than the cached timeout. The hardware-stop dispatch is
    delegated to ``JogService.stop_axis(axis)`` so this module
    never imports ``hardware``.

    Runs for the whole life of the process — it is a safety function,
    so it has no lifetime cap (an earlier 10-minute cap meant to bound
    tests silently disabled jog protection on a real machine) and no
    error may end it: every iteration is guarded. Only cancellation
    (``stop_watchdog`` at shutdown) stops it.
    """
    from hal_service.JogService import (
        failed_stops,
        snapshot_active_jogs,
        stop_axis,
        _unregister_active_jog,
    )

    while True:
        await asyncio.sleep(0.1)
        try:
            now = time.monotonic()
            active = snapshot_active_jogs()
            expired = [
                axis for axis, t in active.items() if now - t > WATCHDOG_TIMEOUT_S
            ]
            retry = [axis for axis in failed_stops() if axis not in active]
        except Exception:
            logger.exception("Watchdog could not read the active jogs")
            continue
        for axis in expired:
            _unregister_active_jog(axis)
            logger.warning(
                "SAFETY WATCHDOG: missed keep-alive on axis %s — STOP",
                axis,
            )
            try:
                await asyncio.to_thread(stop_axis, axis)
            except Exception:
                # HAL holds the axis (JogGuard); the next tick
                # tries again.
                logger.exception(
                    "Watchdog stop failed for axis %s", axis
                )
        for axis in retry:
            try:
                await asyncio.to_thread(stop_axis, axis)
                logger.warning("LinuxCNC confirmed the stop of axis %s now.", axis)
            except Exception as exc:  # noqa: BLE001 - and the next tick
                logger.debug("Stopping axis %s failed again: %s", axis, exc)


# @intent:INT-0004 A continuous jog stops when its keep-alive is 500 ms late
def start_watchdog() -> None:
    """Spawn the watchdog asyncio task.

    Idempotent: a second call while the previous task is still
    running is a no-op.
    """
    global _task

    if _task is not None and not _task.done():
        return

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        # Off the main thread or no running loop yet (e.g. unit
        # tests). The FastAPI lifespan calls us back synchronously
        # *during* the lifespan startup, so a loop is normally
        # available. If it isn't, the watchdog cannot run anyway.
        logger.debug(
            "watchdog: no event loop available; skipping start"
        )
        return

    _task = loop.create_task(_loop())
    logger.info(
        "Jog safety watchdog started (timeout=%dms).", WATCHDOG_TIMEOUT_MS
    )


# @intent:INT-0004 A continuous jog stops when its keep-alive is 500 ms late
def stop_watchdog() -> None:
    """Cancel the watchdog task and reset module state.

    Idempotent. Clears :data:`hal_service.JogService._active_jogs`
    so the next boot starts fresh — under ``uvicorn --reload`` the
    previous task may have left a stale entry behind, and reloading
    should not resume a jog the operator has explicitly cancelled.
    """
    global _task
    if _task is not None:
        _task.cancel()
        _task = None
    # Clear any lingering state so the next boot does not resume a
    # jog whose keep-alive trail was lost when the task was torn down.
    try:
        from hal_service.JogService import clear_active_jogs

        clear_active_jogs()
    except Exception:
        # If the module failed to import in the first place there is
        # nothing to clear.
        pass
    logger.info("Jog safety watchdog stopped.")


__all__ = [
    "start_watchdog",
    "stop_watchdog",
    "WATCHDOG_TIMEOUT_MS",
    "WATCHDOG_TIMEOUT_S",
    "DEFAULT_WATCHDOG_TIMEOUT_MS",
]
