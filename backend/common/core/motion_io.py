"""Fixed LinuxCNC motion I/O channel map (``num_dio=16 num_aio=16``)."""
from __future__ import annotations

NUM_DIO = 16
NUM_AIO = 16

# -- analog outputs (M67 / M68) ---------------------------------------------- #
#: Velocity extrusion ratio (stays at 00: converted .ngc files emit M67 E0).
VE_RATIO = 0
#: Global IO-board motor number (0..n across all IO boards).
MOVE_MOTOR = 9
#: Signed move distance in mm.
MOVE_DISTANCE = 10
#: Move speed in mm/s (accel comes from the board's loadusr config).
MOVE_SPEED = 11
#: Stop mode: 0 none, 1 stop when stop sensor reads TRUE, 2 when FALSE; plus
#: OP_START / OP_WAIT / OP_STOP (io_move_start.ngc, io_move_wait.ngc, io_move_stop.ngc).
MOVE_STOP = 12
#: Global motor ID for HAL feed-assist position-target following.
FOLLOW_MOTOR = 13

# -- digital outputs (M64 / M65) --------------------------------------------- #
#: Level-ack handshake: NGC sets high to start move, waits for MOVE_DONE low.
MOVE_START = 8
#: Edge-ack abort: on_abort.ngc sets high, waits for abort ack, clears.
ABORT = 9
#: Enables HAL feed-assist (ams_feed -> io-<board>.follow.enable).
FOLLOW_ENABLE = 10

# -- digital inputs (M66 P<n>) ----------------------------------------------- #
#: TRUE when idle / move finished; cleared to FALSE when MOVE_START acked.
MOVE_DONE = 8
#: TRUE if the last move was refused, aborted, or failed.
MOVE_ERROR = 9
#: TRUE if the last move stopped because its stop sensor reached the target level.
MOVE_ON_SENSOR = 10
#: Toolhead filament sensor (for checks in NGC).
TOOLHEAD_SENSOR = 11

# -- analog inputs (M66 E<n> L0) --------------------------------------------- #
#: Distance actually moved by the last move in mm (signed).
MOVE_MOVED = 8
#: Error code of the last move (0 = ok, 1 = no motor, 2 = gated, 3 = aborted, 4 = link/board error or timeout,
#: 5 = the motor still runs another move).
MOVE_ERROR_CODE = 9
#: The AMS extruder's temperature in °C (ams_change.ngc refuses a cold nozzle).
NOZZLE_TEMP = 10

# -- stop modes -------------------------------------------------------------- #
STOP_NONE = 0
STOP_ON_TRUE = 1
STOP_ON_FALSE = 2
#: Added to the stop mode: return once the move is accepted / wait for the
#: motor's move (MOVE_SPEED is the timeout in s) / stop the motor.
OP_START = 10
OP_WAIT = 20
OP_STOP = 30

#: The first [io_stepper]'s motor number; the AMS slots have 0 ... 3.
IO_STEPPER_FIRST_MOTOR = 10

# -- error codes ------------------------------------------------------------- #
ERR_OK = 0
ERR_NO_MOTOR = 1
ERR_GATED = 2
ERR_ABORTED = 3
ERR_LINK = 4
ERR_BUSY = 5

_INI_KEYS: tuple[tuple[str, int], ...] = (
    ("VE_RATIO", VE_RATIO),
    ("MOVE_START", MOVE_START),
    ("ABORT", ABORT),
    ("FOLLOW_ENABLE", FOLLOW_ENABLE),
    ("MOVE_DONE", MOVE_DONE),
    ("MOVE_ERROR", MOVE_ERROR),
    ("MOVE_ON_SENSOR", MOVE_ON_SENSOR),
    ("TOOLHEAD_SENSOR", TOOLHEAD_SENSOR),
    ("MOVE_MOTOR", MOVE_MOTOR),
    ("MOVE_DISTANCE", MOVE_DISTANCE),
    ("MOVE_SPEED", MOVE_SPEED),
    ("MOVE_STOP", MOVE_STOP),
    ("FOLLOW_MOTOR", FOLLOW_MOTOR),
    ("MOVE_MOVED", MOVE_MOVED),
    ("MOVE_ERROR_CODE", MOVE_ERROR_CODE),
    ("NOZZLE_TEMP", NOZZLE_TEMP),
)


# @intent:INT-0123 Fixed LinuxCNC motion I/O channel map (num_dio=16 num_aio=16)
def ini_lines() -> list[str]:
    """``[MOTION_IO]`` section lines for ``machine.ini``."""
    return ["[MOTION_IO]", *(f"{name} = {value}" for name, value in _INI_KEYS), ""]


__all__ = [
    "ABORT",
    "ERR_ABORTED",
    "ERR_BUSY",
    "ERR_GATED",
    "ERR_LINK",
    "ERR_NO_MOTOR",
    "ERR_OK",
    "FOLLOW_ENABLE",
    "FOLLOW_MOTOR",
    "IO_STEPPER_FIRST_MOTOR",
    "MOVE_DISTANCE",
    "MOVE_DONE",
    "MOVE_ERROR",
    "MOVE_ERROR_CODE",
    "MOVE_MOTOR",
    "MOVE_MOVED",
    "MOVE_ON_SENSOR",
    "MOVE_SPEED",
    "MOVE_START",
    "MOVE_STOP",
    "NOZZLE_TEMP",
    "NUM_AIO",
    "NUM_DIO",
    "OP_START",
    "OP_STOP",
    "OP_WAIT",
    "STOP_NONE",
    "STOP_ON_FALSE",
    "STOP_ON_TRUE",
    "TOOLHEAD_SENSOR",
    "VE_RATIO",
    "ini_lines",
]
