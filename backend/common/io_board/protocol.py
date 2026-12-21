"""The Remora node protocol's lines (Remora-m8p ``ams/AMS_PROTOCOL.md``):
the AMS node and every ``[io_board]`` speak it.

Host -> node ``<seq> <COMMAND> [args] *XX``, node -> host ``<seq> ok
[values] *XX`` / ``<seq> err <code> <text> *XX`` / ``! <event> *XX``;
``XX`` is the XOR of every byte before `` *``.
"""
from __future__ import annotations

from dataclasses import dataclass, field

#: what this host speaks: 2 adds GATE, ADC, FOLLOW (``AMS_PROTOCOL.md``)
PROTOCOL_VERSION = 2
#: the oldest node it still talks to (without those three)
MIN_PROTOCOL_VERSION = 1
LINE_MAX = 120

# MOTOR flags
FLAG_DIR_INVERT = 1
FLAG_ENABLE_HIGH = 2
# INPUT flags (bits 1-2: the pull)
FLAG_INPUT_INVERT = 1
PULL_UP = 1
PULL_DOWN = 2
# OUTPUT flags
FLAG_OUTPUT_INVERT = 1
FLAG_OUTPUT_SAFE_HIGH = 2
#: the node's limits (``AMS_PROTOCOL.md``)
MAX_MOTORS = 8
MAX_INPUTS = 16
MAX_OUTPUTS = 8
MAX_ANALOG = 4
#: STATUS / FOLLOW: 0 ... 1 as 0 ... 10000
ANALOG_SCALE = 10000
# STATUS motor flags
MOTOR_MOVING = 1
MOTOR_ENABLED = 2
MOTOR_ON_INPUT = 4
MOTOR_FOLLOWING = 8
MOTOR_LIMIT = 16


# @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
def checksum(text: str) -> int:
    value = 0
    for byte in text.encode("ascii"):
        value ^= byte
    return value


# @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
def encode_line(seq: int, command: str) -> bytes:
    body = f"{seq} {command}"
    if len(body) + 4 > LINE_MAX:
        raise ValueError(f"node line too long: {body!r}")
    return f"{body} *{checksum(body):02X}\n".encode("ascii")


@dataclass(frozen=True)
class Line:
    #: the command's seq; ``None`` for an event (``!``)
    seq: int | None
    #: "ok", "err" or the event's name ("boot", "safe")
    kind: str
    fields: tuple[str, ...]


# @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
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


# @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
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

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    @property
    def moving(self) -> bool:
        return bool(self.flags & MOTOR_MOVING)

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    @property
    def enabled(self) -> bool:
        return bool(self.flags & MOTOR_ENABLED)

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    @property
    def ended_on_input(self) -> bool:
        return bool(self.flags & MOTOR_ON_INPUT)

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    @property
    def following(self) -> bool:
        return bool(self.flags & MOTOR_FOLLOWING)

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    @property
    def limit_hit(self) -> bool:
        return bool(self.flags & MOTOR_LIMIT)


@dataclass(frozen=True)
class AmsStatus:
    state: str
    inputs: int
    outputs: int
    motors: tuple[MotorStatus, ...]
    #: analog channel -> 0 ... 1 (protocol 2)
    analog: dict[int, float] = field(default_factory=dict)

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def input(self, index: int) -> bool:
        return bool(self.inputs >> index & 1)

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    @property
    def gated(self) -> bool:
        """The node's enable input (``GATE``) is off: nothing moves."""
        return self.state == "gated"

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    @classmethod
    def parse(cls, fields: tuple[str, ...]) -> AmsStatus:
        if len(fields) < 3:
            raise ValueError(f"node STATUS: {' '.join(fields)!r}")
        motors = []
        analog: dict[int, float] = {}
        for item in fields[3:]:
            if item.startswith("a"):
                channel, _, value = item[1:].partition(":")
                analog[int(channel)] = int(value) / ANALOG_SCALE
                continue
            position, _, flags = item.partition(":")
            motors.append(MotorStatus(int(position), int(flags or 0)))
        return cls(fields[0], int(fields[1], 16), int(fields[2], 16), tuple(motors), analog)


__all__ = [
    "FLAG_DIR_INVERT",
    "FLAG_ENABLE_HIGH",
    "FLAG_INPUT_INVERT",
    "FLAG_OUTPUT_INVERT",
    "FLAG_OUTPUT_SAFE_HIGH",
    "ANALOG_SCALE",
    "MAX_ANALOG",
    "MAX_INPUTS",
    "MAX_MOTORS",
    "MAX_OUTPUTS",
    "MIN_PROTOCOL_VERSION",
    "MOTOR_ENABLED",
    "MOTOR_FOLLOWING",
    "MOTOR_LIMIT",
    "MOTOR_MOVING",
    "MOTOR_ON_INPUT",
    "PROTOCOL_VERSION",
    "PULL_DOWN",
    "PULL_UP",
    "AmsStatus",
    "Line",
    "MotorStatus",
    "checksum",
    "encode_line",
    "parse_line",
    "pin_flags",
]
