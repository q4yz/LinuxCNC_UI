"""Thread-local LinuxCNC status (``stat``) channel management."""
from __future__ import annotations

import threading
from typing import Any, Optional

from .core import _LazyChannel

_thread_local = threading.local()


# @intent:INT-0143 Thread-local LinuxCNC status (stat) channel management
def _thread_stat_channel() -> _LazyChannel:
    """This calling thread's own `stat` channel wrapper (lazy)."""
    channel = getattr(_thread_local, "stat_ch", None)
    if channel is None:
        channel = _LazyChannel("stat")
        _thread_local.stat_ch = channel
    return channel


# @intent:INT-0143 Thread-local LinuxCNC status (stat) channel management
def get_stat_channel() -> Optional[Any]:
    """Retrieve the calling thread's own LinuxCNC status channel.

    One independent NML connection per thread — see INT-0143
    for why this is not a single shared global.
    """
    return _thread_stat_channel().get()


# @intent:INT-0143 Thread-local LinuxCNC status (stat) channel management
def is_stat_connected() -> bool:
    """Whether the calling thread's own `stat` channel has connected."""
    return _thread_stat_channel().is_connected()


__all__ = ["get_stat_channel", "is_stat_connected"]
