"""The HAL signals that several components may write to.

Every signal not listed here has exactly one writer. To let several
components write one, add a line; ``get_signal("<name>").write(...)`` and
the constant do the same. The gates are built from the writers a machine
really has: none = nothing, one = a direct net, several = a gate chain.

``webgui_connections.hal`` (kept across regenerations) names some gates:
do not rename those.
"""

from .netlist import Logic, SignalDef

# order 0.5: after every component of tier 0, before the motion controller.
PROBE_INPUT = SignalDef("probe-or-out", Logic.OR, gate="probe-or", order=0.5)
ESTOP_FAULTS = SignalDef("estop-fault-any", Logic.OR, gate="estop-fault-or", order=0.5)
AMS_PAUSE = SignalDef("ams-pause", Logic.OR, gate="ams-pause-or", order=3)

# IO boards: the abort to every board, and their move results as one.
IO_ABORT = SignalDef("io-abort", Logic.OR, gate="io-abort-or")
IO_ALL_DONE = SignalDef("io-all-done", Logic.AND, gate="io-all-done-and")
IO_ANY_DONE = SignalDef("io-any-done", Logic.OR, gate="io-any-done-or")
IO_ERROR = SignalDef("io-move-error", Logic.OR, gate="io-error-or")
IO_ON_SENSOR = SignalDef("io-move-on-sensor", Logic.OR, gate="io-on-sensor-or")
IO_MOVED = SignalDef("io-move-moved", Logic.SUM, gate="io-moved-sum")
IO_ERROR_CODE = SignalDef("io-move-error-code", Logic.SUM, gate="io-error-code-sum")
