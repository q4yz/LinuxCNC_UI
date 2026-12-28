"""Hardware connection layer — package facade."""
# @intent-file:INT-0015 The package is named Connection (capital C) to match every import on Linux
from __future__ import annotations

from .core import (
    USE_MOCK,
    HAS_HAL,
    hal,
    linuxcnc,
    MachineState,
    MachineMode,
    RcsStatus,
    _LazyChannel,
    INITIAL_BACKOFF_S,
    MAX_BACKOFF_S,
    read_hal_pin,
)
from .channel_stat import get_stat_channel, is_stat_connected
from .channel_error import get_error_channel, is_error_connected, read_error_history, message_severity
from .channel_cmd import (
    _cmd_ch,
    get_cmd_channel,
    is_cmd_connected,
    execute_gcode,
    dispatch_mdi,
    execute_sync_cmd,
    execute_stop_cmd,
    connect_command_channels,
    stoppable_sequence,
    sequence_stopped,
    ensure_mdi_mode,
)
from .errors import (
    CommandError,
    CommandRejectedError,
    CommandTimeoutError,
    LinuxCNCUnavailableError,
)
from ..DeviceConfigReader import DeviceConfigReader


# @intent:INT-0015 The package is named Connection (capital C) to match every import on Linux
def is_linuxcnc_connected() -> bool:
    """Check if this thread's NML channels have successfully connected.

    ``stat``/``error_channel`` are per-thread (see ``channel_stat.py``)
    — this reports the calling thread's own connection state for
    those two, plus the shared ``command`` channel's.
    """
    return is_stat_connected() and is_cmd_connected() and is_error_connected()


__all__ = [
    "USE_MOCK",
    "HAS_HAL",
    "hal",
    "linuxcnc",
    "is_linuxcnc_connected",
    "execute_sync_cmd",
    "execute_stop_cmd",
    "connect_command_channels",
    "stoppable_sequence",
    "sequence_stopped",
    "execute_gcode",
    "dispatch_mdi",
    "ensure_mdi_mode",
    "read_error_history",
    "message_severity",
    "read_hal_pin",
    "DeviceConfigReader",
    "MachineState",
    "MachineMode",
    "RcsStatus",
    "get_stat_channel",
    "get_cmd_channel",
    "get_error_channel",
    "CommandError",
    "CommandRejectedError",
    "CommandTimeoutError",
    "LinuxCNCUnavailableError",
]
