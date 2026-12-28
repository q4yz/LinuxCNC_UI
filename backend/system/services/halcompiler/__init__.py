"""HAL compiler: hardware.json -> a functional ``machine.hal``.

:class:`.MachineValidator` answers "can this machine be compiled, and if
not, why not" (Phase 0 — no emission); :class:`.HalPinValidator` checks
``type: hal`` sensor pins against the generated HAL. :func:`.compile_machine_hal` is the
emitter: it assembles every component/MCU mapper's contribution and
renders the result. **Callers must validate first** — the assembler
trusts a zero-error payload and does not re-check referential or
motion-class rules.

Phase 1 covers class A (step/dir realtime, parallel port); Phase 2
adds class B (position-command, Remora SPI). A
:class:`.HalAssembler.UnsupportedMcuError` on any other MCU connection
type — including ``remora-eth``, still unrouted — is the honest "not
implemented yet" rather than silently wrong output. Component specs
live in ``.agent/component/``.
"""

from mappers.machineconfig import PinStringMapper
from models.machineconfig.HardwareJsonModels import Fan

from .HalAssembler import HalAssembler, UnsupportedMcuError, assemble_machine
from .HalPinValidator import HalPinValidator
from models.machineconfig.HardwareRecords import HardwareRecords
from .components.Adxl345WebguiMapper import Adxl345WebguiMapper
from .components.BedMeshWebguiMapper import BedMeshWebguiMapper
from .components.EstopWebguiMapper import EstopWebguiMapper
from .components.ExtruderGuardHalMapper import ExtruderGuardHalMapper
from .components.ExtruderGuardWebguiMapper import ExtruderGuardWebguiMapper
from .components.FanWebguiMapper import FanWebguiMapper
from .components.HeaterWebguiMapper import HeaterWebguiMapper
from .components.InputPinHalMapper import InputPinHalMapper
from .components.AnalogInputWebguiMapper import AnalogInputWebguiMapper
from .components.InputPinWebguiMapper import InputPinWebguiMapper
from .components.AmsWebguiMapper import AmsWebguiMapper
from .components.JointShapeHalMapper import JointShapeHalMapper
from .components.JogGuardHalMapper import JogGuardHalMapper
from .components.JointShapeWebguiMapper import JointShapeWebguiMapper
from .components.LedWebguiMapper import LedWebguiMapper
from .components.McuResetWebguiMapper import McuResetWebguiMapper
from .components.OutputPinWebguiMapper import OutputPinWebguiMapper
from .components.PauseInspectWebguiMapper import PauseInspectWebguiMapper
from .components.SpindleWebguiMapper import SpindleWebguiMapper
from .components.TemperatureSensorHalMapper import TemperatureSensorHalMapper
from .components.TemperatureSensorWebguiMapper import TemperatureSensorWebguiMapper
from .components.ZTiltWebguiMapper import ZTiltWebguiMapper
from . import signals as signals  # the list get_signal() looks in
from .netlist import new_netlist
from .renderer import render_hal
from .MachineValidator import MachineValidator, validate_machine


# @intent:INT-0074 The HAL compiler turns hardware.json into machine.hal in two passes
def compile_machine_hal(payload: dict[str, object], user_hal: str = "") -> str:
    """Validate, then assemble and render — the one-call happy path.

    Raises :class:`ValueError` (with every diagnostic's text) if the
    payload has any error-level finding, including the ``type: hal``
    sensor pins :class:`HalPinValidator` checks against the result
    and ``user_hal``; warnings do not block.
    """
    diagnostics = validate_machine(payload)
    hal = ""
    if not MachineValidator.has_errors(diagnostics):
        hal = render_hal(assemble_machine(payload))
        diagnostics += HalPinValidator.diagnostics(payload, hal, user_hal)
    if MachineValidator.has_errors(diagnostics):
        details = "\n".join(str(d) for d in diagnostics if d.is_error)
        raise ValueError(f"machine does not compile:\n{details}")
    return hal


# @intent:INT-0074 The HAL compiler turns hardware.json into machine.hal in two passes
def render_webgui_connections(payload: dict[str, object]) -> str:
    """Estop/Pause-&-Inspect/spindle/heater/sensor/fan/MCU-reset UI bindings — `net`
    lines for a fresh ``webgui_connections.hal``, not ``machine.hal``.

    Used only to *seed* a machine's ``webgui_connections.hal`` the
    first time it's generated — ``generate_machine_templates``
    preserves hand edits on every regenerate after that, so this
    never overwrites an operator's own wiring (see
    ``SpindleWebguiMapper``/``HeaterWebguiMapper``/``EstopWebguiMapper``/
    ``PauseInspectWebguiMapper``/``FanWebguiMapper`` for why the pin
    names have to match the runtime's own convention exactly).

    Deliberately independent of :func:`compile_machine_hal` /
    :func:`validate_machine` — a spindle or heater with a real pin
    still deserves a working UI binding even if some unrelated part
    of the machine doesn't validate yet. No estop and no spindle/heater/
    fan entities (a payload predating one of these requirements, or a
    bare test fixture) returns an empty string.

    A ``kind: "heater"`` fan gets no binding at all — never operator/
    G-code commandable, see `.agent/component/fan.md`. Neither does a
    ``kind: "part"`` fan whose pin sits in ``duplicate_pin_overrides``
    (the heater/fan-shares-a-pin case `hardware_json_generator`
    auto-populates that list for, or an operator's own explicit
    entry): `HalAssembler` renames that fan's signal onto whatever
    else already claims the physical pin, so a standalone
    ``webgui.<fan_id>`` binding here would land on a signal name
    `machine.hal` never actually uses — silently disconnected from
    the real output, not a working control surface.
    """
    duplicate_pin_overrides = {
        str(p) for p in (payload.get("duplicate_pin_overrides") or [])
    }

    # @intent:INT-0074 The HAL compiler turns hardware.json into machine.hal in two passes
    def _fan_pin_is_shared(fan: Fan) -> bool:
        if not fan.pin:
            return False
        try:
            return PinStringMapper.from_string(fan.pin).qualified in duplicate_pin_overrides
        except ValueError:
            return False

    with new_netlist() as netlist:
        if HardwareRecords.estop(payload) is not None:
            EstopWebguiMapper.connect()
            # Pause & Inspect is machine-level (every machine has a Z axis
            # — `[machine]` compilation only accepts `kinematics:
            # cartesian`), not tied to any tool entry, so it rides the same
            # "is this a real machine payload" gate as Estop rather than a
            # `tools[]`/`fans[]` presence check.
            bed_mesh = HardwareRecords.bed_mesh(payload) is not None
            # the mesh is realtime now (bedmesh): Z's external offset is the
            # lift's and the live Z offset's alone
            PauseInspectWebguiMapper.connect()
            JogGuardHalMapper.connect()
            if bed_mesh:
                BedMeshWebguiMapper.connect()
        joints = HardwareRecords.joints(payload)
        velocity_extruder = HalAssembler(payload).velocity_extruder() if HardwareRecords.tools(payload) else None
        for tool in HardwareRecords.tools(payload):
            if tool.type == "spindle_digital":
                SpindleWebguiMapper.connect(tool)
            elif tool.type in ("extruder", "heated_bed"):
                HeaterWebguiMapper.connect(tool)
                HeaterWebguiMapper.connect_pid_tune(tool)
                # halui.abort exists only once halui runs: the guard's other half.
                if ExtruderGuardHalMapper.guarded_joint(tool, joints) is not None:
                    ExtruderGuardWebguiMapper.connect(tool, tool.id == velocity_extruder)
        for led in HardwareRecords.leds(payload):
            LedWebguiMapper.connect(led)
        z_tilt = HardwareRecords.z_tilt(payload)
        if z_tilt is not None:
            ZTiltWebguiMapper.connect(z_tilt)
        JointShapeWebguiMapper.connect(
            JointShapeHalMapper.shaped_joints(payload), JointShapeHalMapper.aligned_joints(payload),
            ExtruderGuardHalMapper.component(velocity_extruder) if velocity_extruder else None)
        Adxl345WebguiMapper.connect(HardwareRecords.adxl345(payload))
        for sensor in TemperatureSensorHalMapper.unclaimed_sensors(payload):
            TemperatureSensorWebguiMapper.connect(sensor)
        for fan in HardwareRecords.fans(payload):
            if fan.kind == "part" and not _fan_pin_is_shared(fan):
                FanWebguiMapper.connect(fan)
        for mcu in HardwareRecords.mcus(payload):
            McuResetWebguiMapper.connect(mcu)
        input_pins = HardwareRecords.input_pins(payload)
        latched = InputPinHalMapper.latched_output_ids(input_pins)
        for output_pin in HardwareRecords.output_pins(payload):
            OutputPinWebguiMapper.connect(output_pin, output_pin.id in latched)
        commands = InputPinHalMapper.mdi_commands(input_pins)
        for input_pin in input_pins:
            InputPinWebguiMapper.connect(input_pin, commands)
        for analog_in in HardwareRecords.analog_inputs(payload):
            AnalogInputWebguiMapper.connect(analog_in)
        ams = HardwareRecords.ams(payload)
        if ams is not None:
            AmsWebguiMapper.connect(ams)
        lines = netlist.lines()
    return "\n".join(lines).rstrip("\n") + "\n" if lines else ""


__all__ = [
    "HalAssembler",
    "MachineValidator",
    "UnsupportedMcuError",
    "assemble_machine",
    "compile_machine_hal",
    "HalPinValidator",
    "render_hal",
    "render_webgui_connections",
    "validate_machine",
]
