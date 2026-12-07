"""The AMS node's lines (Remora-m8p ``ams/AMS_PROTOCOL.md``).

Host -> node ``<seq> <COMMAND> [args] *XX``, node -> host ``<seq> ok
[values] *XX`` / ``<seq> err <code> <text> *XX`` / ``! <event> *XX``;
``XX`` is the XOR of every byte before `` *``.
"""
from __future__ import annotations

from dataclasses import dataclass

PROTOCOL_VERSION = 1
LINE_MAX = 120

# MOTOR flags
FLAG_DIR_INVERT = 1
FLAG_ENABLE_HIGH = 2
# INPUT flags
FLAG_INPUT_INVERT = 1
PULL_UP = 1
PULL_DOWN = 2
# STATUS motor flags
MOTOR_MOVING = 1
MOTOR_ENABLED = 2
MOTOR_ON_INPUT = 4


# @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
def checksum(text: str) -> int:
    value = 0
    for byte in text.encode("ascii"):
        value ^= byte
    return value


# @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
def encode_line(seq: int, command: str) -> bytes:
    body = f"{seq} {command}"
    if len(body) + 4 > LINE_MAX:
        raise ValueError(f"AMS line too long: {body!r}")
    return f"{body} *{checksum(body):02X}\n".encode("ascii")


@dataclass(frozen=True)
class Line:
    #: the command's seq; ``None`` for an event (``!``)
    seq: int | None
    #: "ok", "err" or the event's name ("boot", "safe")
    kind: str
    fields: tuple[str, ...]


# @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
def parse_line(raw: str) -> Line | None:
    """One received line; ``None`` when it is noise or its checksum is wrong."""
    text = raw.strip("\r\n ")
    star = text.rfind(" *")
    if star < 0:
        return None
    try:
        expected = int(text[star + 2:], 16)
    except ValueError:
        return None
    body = text[:star]
    if checksum(body) != expected:
        return None
    parts = body.split()
    if len(parts) < 2:
        return None
    if parts[0] == "!":
        return Line(None, parts[1], tuple(parts[2:]))
    try:
        seq = int(parts[0])
    except ValueError:
        return None
    if parts[1] not in ("ok", "err"):
        return None
    return Line(seq, parts[1], tuple(parts[2:]))


# @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
def pin_flags(pin: str) -> tuple[str, bool, int]:
    """``"!^PA_5"`` -> ``("PA_5", inverted, pull)`` (pull 0 none, 1 up, 2 down)."""
    mods = ""
    while pin and pin[0] in "!^~":
        mods, pin = mods + pin[0], pin[1:]
    pull = PULL_UP if "^" in mods else PULL_DOWN if "~" in mods else 0
    return pin, "!" in mods, pull


@dataclass(frozen=True)
class MotorStatus:
    position: int
    flags: int

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    @property
    def moving(self) -> bool:
        return bool(self.flags & MOTOR_MOVING)

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    @property
    def enabled(self) -> bool:
        return bool(self.flags & MOTOR_ENABLED)

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    @property
    def ended_on_input(self) -> bool:
        return bool(self.flags & MOTOR_ON_INPUT)


@dataclass(frozen=True)
class AmsStatus:
    state: str
    inputs: int
    outputs: int
    motors: tuple[MotorStatus, ...]

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    def input(self, index: int) -> bool:
        return bool(self.inputs >> index & 1)

    # @intent:INT-0016 An AMS (Remora AMS node) runs behind the ACE's client interface
    @classmethod
    def parse(cls, fields: tuple[str, ...]) -> AmsStatus:
        if len(fields) < 3:
            raise ValueError(f"AMS STATUS: {' '.join(fields)!r}")
        motors = []
        for field in fields[3:]:
            position, _, flags = field.partition(":")
            motors.append(MotorStatus(int(position), int(flags or 0)))
        return cls(fields[0], int(fields[1], 16), int(fields[2], 16), tuple(motors))


__all__ = [
    "PROTOCOL_VERSION",
    "AmsStatus",
    "Line",
    "MotorStatus",
    "checksum",
    "encode_line",
    "parse_line",
    "pin_flags",
]
