"""Shared LinuxCNC command channels and thread-safe execution dispatchers.

LinuxCNC's module keeps Python's GIL while it sends and in
``wait_complete()``. On a real machine a command channel is therefore a
process of its own (``command_process.CommandProcess``); the mock is
called directly. Calling ``linuxcnc.command()`` in this process would
freeze the telemetry, the jog watchdog and every stop with it.

Two lanes, each with its own channel and lock:

* the normal lane: ``_cmd_lock`` is held over each whole round-trip (the
  MDI mode switch, the dispatch, ``wait_complete``), as ``wait_complete``
  tracks one command per channel. NOT reentrant: only the public
  functions take it, once each.
* the stop lane (:func:`execute_stop_cmd`): jog stop, abort, pause,
  E-stop. It never waits for the normal lane. LinuxCNC's command buffer is
  a queue, so neither lane overwrites the other's command.

A routine of several MDI lines runs in :func:`stoppable_sequence`: after an
abort or E-stop its next line is refused. LinuxCNC only drops the line it
runs, and is ready for the next one at once.
"""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from typing import Any, Dict, Iterator, Optional

from .errors import (
    CommandError,
    CommandRejectedError,
    CommandStillRunningError,
    LinuxCNCUnavailableError,
)

from core.NonRepeatingLogger import NonRepeatingLogger

from .command_process import CommandProcess
from .core import USE_MOCK, MachineMode, RcsStatus, _LazyChannel
from .channel_stat import get_stat_channel

logger = NonRepeatingLogger("backend.hardware.connection.channel_cmd")

_cmd_ch = _LazyChannel("command", None if USE_MOCK else CommandProcess)
_stop_ch = _LazyChannel("command", None if USE_MOCK else CommandProcess)
# @intent-file:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
_cmd_lock = threading.Lock()
_stop_lock = threading.Lock()
_stop_count_lock = threading.Lock()
#: Aborts and E-stops sent so far, and the count a sequence started at.
_stops = 0
_sequence = threading.local()
#: G91 in ``stat.gcodes`` (ten times the number).
_G91 = 910


# @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
def get_cmd_channel() -> Optional[Any]:
    """Retrieve the underlying LinuxCNC command channel (shared)."""
    return _cmd_ch.get()


# @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
def get_stop_channel() -> Optional[Any]:
    """The stop lane's command channel."""
    return _stop_ch.get()


# @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
def connect_command_channels() -> None:
    """Start both command processes in the background: the first stop must
    not wait for one to start."""

    # @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
    def connect() -> None:
        while not (_stop_ch.get() and _cmd_ch.get()):
            time.sleep(1.0)

    if not USE_MOCK:
        threading.Thread(target=connect, name="command-channels", daemon=True).start()


# @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
@contextmanager
def stoppable_sequence() -> Iterator[None]:
    """The MDI lines this thread sends belong together: after an abort or
    E-stop the rest of its commands is refused. Also a decorator."""
    if getattr(_sequence, "stops", None) is not None:
        yield
        return
    _sequence.stops = _stops
    try:
        yield
    finally:
        stopped = sequence_stopped()
        _sequence.stops = None
        if stopped:
            _leave_relative_mode()


# @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
def _leave_relative_mode() -> None:
    """A stopped sequence never got to its own G90: the operator's next
    absolute move would be a relative one."""
    stat = get_stat_channel()
    if stat is None:
        return
    try:
        stat.poll()
        if not stat.estop and _G91 in stat.gcodes:
            dispatch_mdi("G90")
    except Exception as exc:  # noqa: BLE001 - the sequence has its own reason to report
        logger.error("G90 after the stop failed: %s", exc)


# @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
def sequence_stopped() -> bool:
    """An abort or E-stop was sent since this thread's sequence began."""
    begun = getattr(_sequence, "stops", None)
    return begun is not None and begun != _stops


# @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
def _refuse_if_stopped() -> None:
    if sequence_stopped():
        raise CommandRejectedError("stopped by the operator")


# @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
def _abort_if_stopped() -> None:
    """The stop overtook the command that was just sent: stop that too."""
    if sequence_stopped():
        _run(get_stop_channel(), _stop_lock, "abort", 0)
        _refuse_if_stopped()


# @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
def is_cmd_connected() -> bool:
    """Whether the shared `command` channel has connected."""
    return _cmd_ch.is_connected()


# ---------------------------------------------------------------------------
# Private Helper Functions
# ---------------------------------------------------------------------------
# @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
def _wait_for_completion(cmd_channel: Any, timeout: float) -> None:
    """
    Block until the LinuxCNC command completes, fails, or times out.

    Args:
        cmd_channel: The active LinuxCNC command channel.
        timeout (float): The maximum time to wait in seconds.

    Raises:
        CommandRejectedError (400): If the command returns an execution error.
        CommandStillRunningError (408): If the command exceeds the timeout.
    """
    if timeout <= 0:
        return

    result = cmd_channel.wait_complete(timeout)

    if result == RcsStatus.DONE:
        return
    elif result == RcsStatus.ERROR:
        raise CommandRejectedError("Command execution error")
    else:
        raise CommandStillRunningError("Command timed out")


# @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
def _switch_to_mdi_mode(stat_channel: Any, cmd_channel: Any) -> None:
    """
    Safely switch the machine to MDI mode if it is not already in it.

    Args:
        stat_channel: The active LinuxCNC status channel.
        cmd_channel: The active LinuxCNC command channel.
    """
    stat_channel.poll()
    if stat_channel.task_mode != MachineMode.MDI:
        cmd_channel.mode(MachineMode.MDI)
        _wait_for_completion(cmd_channel, timeout=1.0)


# ---------------------------------------------------------------------------
# Public Execution Commands
# ---------------------------------------------------------------------------
# @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
def execute_gcode(gcode: str, timeout: float = 10.0) -> Dict[str, Any]:
    """
    Execute raw G-code via LinuxCNC MDI mode.

    Automatically switches the machine to MDI mode if required, sends the
    command, and awaits completion.

    Args:
        gcode (str): The G-code string to execute.
        timeout (float): The maximum wait time in seconds. Defaults to 10.0.

    Returns:
        dict: A status dictionary containing the executed G-code.

    Raises:
        LinuxCNCUnavailableError (503): If the LinuxCNC channels are unavailable.
        CommandRejectedError (400): If the G-code triggers an execution error.
        CommandTimeoutError (408): If the command times out.
        CommandError (500): On unexpected internal errors.
    """
    cmd = get_cmd_channel()
    stat = get_stat_channel()

    if cmd is None or stat is None:
        raise LinuxCNCUnavailableError("LinuxCNC is not running. Start LinuxCNC and retry.")

    try:
        with _cmd_lock:
            _switch_to_mdi_mode(stat, cmd)
            cmd.mdi(gcode)

            # We catch the inner exception from _wait_for_completion
            # and re-raise it with G-Code specific context if needed.
            try:
                _wait_for_completion(cmd, timeout)
            except CommandRejectedError:
                raise CommandRejectedError(f"G-code execution error: {gcode}")

        return {"status": "success", "gcode": gcode}

    except CommandError:
        # Re-raise known command errors (400, 408, 503) cleanly
        raise
    except Exception as e:  # noqa: BLE001
        logger.error("G-code execution failed: %s", e)
        raise CommandError(str(e))


# @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
def dispatch_mdi(gcode: str, ack_timeout: float = 1.0) -> Optional[int]:
    """
    Hand one MDI line to LinuxCNC without waiting for its motion to finish.

    Unlike :func:`execute_gcode`, ``_cmd_lock`` is only held for the
    mode switch, the dispatch and a short acknowledgement wait — never
    for the move itself. A long MDI move (a macro's ``G1``, a probe)
    would otherwise hold the lock for its whole duration and stall
    every other command. Callers that need
    sequential execution wait for the interpreter to go idle
    themselves, outside the lock (see ``MacroExecutionService``).

    Args:
        gcode (str): The G-code line to dispatch.
        ack_timeout (float): How long to wait for LinuxCNC to accept
            the command. A timeout here is not an error — the line is
            still queued, just not finished.

    Returns:
        The command's serial number (compare against
        ``stat.echo_serial_number``), or ``None`` if the channel does
        not expose one.

    Raises:
        LinuxCNCUnavailableError (503): If the LinuxCNC channels are unavailable.
        CommandRejectedError (400): If LinuxCNC rejects the command.
        CommandError (500): On unexpected internal errors.
    """
    cmd = get_cmd_channel()
    stat = get_stat_channel()

    if cmd is None or stat is None:
        raise LinuxCNCUnavailableError("LinuxCNC is not running. Start LinuxCNC and retry.")

    try:
        with _cmd_lock:
            _switch_to_mdi_mode(stat, cmd)
            _refuse_if_stopped()
            cmd.mdi(gcode)
            result = cmd.wait_complete(ack_timeout)
            serial = getattr(cmd, "serial", None)
    except CommandError:
        raise
    except Exception as e:  # noqa: BLE001
        logger.error("MDI dispatch failed: %s", e)
        raise CommandError(str(e))

    _abort_if_stopped()
    if result == RcsStatus.ERROR:
        raise CommandRejectedError(f"G-code execution error: {gcode}")
    return serial


# @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
def execute_sync_cmd(cmd_name: str, timeout: float = 0, *args) -> Dict[str, str]:
    """
    Dispatch a named command directly to the LinuxCNC command channel.

    Args:
        cmd_name (str): The exact name of the method to call on the command channel.
        timeout (float): How long to wait for completion in seconds (0 for async).
        *args: Variable arguments to pass to the command method.

    Returns:
        dict: A success status dictionary `{"status": "success"}`.

    Raises:
        LinuxCNCUnavailableError (503): If the LinuxCNC command channel is unavailable.
        CommandError (500): If the command does not exist or an internal error occurs.
        CommandRejectedError (400): If the command returns an execution error.
        CommandTimeoutError (408): If the command exceeds `timeout`.
    """
    _refuse_if_stopped()
    try:
        return _run(get_cmd_channel(), _cmd_lock, cmd_name, timeout, *args)
    finally:
        _abort_if_stopped()


# @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
def execute_stop_cmd(cmd_name: str, timeout: float = 0, *args) -> Dict[str, str]:
    """:func:`execute_sync_cmd` on the stop lane, for what stops the machine."""
    global _stops
    if cmd_name in ("abort", "state"):
        with _stop_count_lock:
            _stops += 1
    return _run(get_stop_channel(), _stop_lock, cmd_name, timeout, *args)


# @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
def _run(cmd: Optional[Any], lock: threading.Lock, cmd_name: str, timeout: float, *args) -> Dict[str, str]:
    if cmd is None:
        raise LinuxCNCUnavailableError("LinuxCNC is not running. Start LinuxCNC and retry.")

    # 1. Resolve command binding
    try:
        func = getattr(cmd, cmd_name)
    except AttributeError:
        raise CommandError(f"Command '{cmd_name}' not implemented in hardware interface.")

    # 2. Execute and wait
    try:
        with lock:
            func(*args)
            _wait_for_completion(cmd, timeout)
        return {"status": "success"}
    except CommandError:
        raise
    except Exception as e:  # noqa: BLE001
        logger.error(f"Command execution failed: {e}")
        raise CommandError(str(e))


# @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
def ensure_mdi_mode() -> None:
    """Force the machine into MDI mode immediately with a standard 5-second timeout."""
    execute_sync_cmd("mode", 5.0, MachineMode.MDI)


__all__ = [
    "get_cmd_channel",
    "is_cmd_connected",
    "execute_gcode",
    "dispatch_mdi",
    "execute_sync_cmd",
    "execute_stop_cmd",
    "connect_command_channels",
    "stoppable_sequence",
    "sequence_stopped",
    "get_stop_channel",
    "ensure_mdi_mode",
]
