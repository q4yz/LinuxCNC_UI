"""A Remora AMS node (``[ams]``): a filament changer on any Remora board,
driven over a serial line outside the realtime loop.

The node firmware and its protocol are Remora-m8p's
``Firmware/FirmwareSource/Remora-OS6/ams`` (``AMS_PROTOCOL.md``): ASCII
lines with a sequence number and an XOR checksum; on every connect the
host sends the motors and sensors from ``[ams]`` / ``[ams_slot <n>]``.

* :mod:`.protocol` — lines, checksums, pins, ``STATUS``
* :mod:`.client`   — :class:`AmsClient`, the same surface as
  :class:`..ace.AceClient`, so :class:`..AceChanger.AceChanger` and
  :class:`..AceService.AceService` run an AMS like an ACE
* :mod:`.sim`      — a simulated node for tests and UI work
"""
from .client import AmsClient, AmsError
from io_board.protocol import AmsStatus, checksum, encode_line, parse_line, pin_flags

__all__ = ["AmsClient", "AmsError", "AmsStatus", "checksum", "encode_line", "parse_line", "pin_flags"]
