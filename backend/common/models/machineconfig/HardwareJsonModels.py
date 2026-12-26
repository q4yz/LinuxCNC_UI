"""Pydantic models for the canonical ``hardware.json`` v2 shape.

The ``hardware.json`` payload is the machine's hardware contract —
emitted by the Klipper compiler, consumed by the runtime (the
temperature module seeds its sensors from ``temperature_sensors``,
the jog watchdog reads the endstop records, the ToolPanel reads
the ``tools`` list, etc.).

Versioning
----------
The top-level model is pinned to ``version: "2.1"`` so the
consumer can branch on the shape without guessing. The shape is
flat with explicit ``id`` fields so every cross-reference is a
string handle — the cross-reference validator walks the graph in
one pass and rejects any unresolved link.

Naming convention
-----------------
Entity list names are the type discriminator. ``temperature_sensors``
and ``fans`` stay as separate top-level lists because they can exist
without an associated tool (CPU temp sensors, standalone cooling
fans). ``tools`` is the operator-facing list — every entity the
operator can command from the dashboard — and it absorbs what used
to be the ``heaters`` list. ``extruder`` and ``heated_bed`` both
land in ``tools`` with a ``type`` discriminator; spindle variants
land there too. A future ``laser`` type is reserved on the schema
literal but no current compiler emits it.

Cross-references inside a tool entry resolve into the matching
top-level list — ``tool.sensor`` into ``temperature_sensors[].id``,
``tool.fan`` into ``fans[].id``. The parent list is the type
discriminator; a spindle tool's ``pwm_pin`` does NOT resolve into
``fans`` even when a fan happens to share the pin.

Axis identification
-------------------
An axis is identified by a string ``id`` (the canonical LinuxCNC
letter — ``x``, ``y``, ``z``, ``a``, ...) and lists its constituent
joints as ``joint_numbers: list[int]``. ``joints`` are the motors
(physical steppers) — they keep their own ``joint_number`` integer
that maps to a Remora stepgen channel ``remora.joint.{N}.*``. An
axis owns one or more joints; a multi-motor axis (e.g. dual-motor
Y) lists every driving joint in ``joint_numbers``.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


#: Connection types accepted on an MCU section. Mirrors
#: :data:`machineconfig_schema.ALLOWED_CONNECTION_TYPES`
#: so the hardware.json consumer can branch on the same vocabulary
#: the parser enforces.
HARDWARE_MCU_CONNECTION_TYPES = frozenset(
    {
        "vfd_rs485",
        "rs485",
        "remora-spi",
        "remora-eth",
        "remora-can",
        "parallelport",
        "ethercat",
        "usb_arduino",
        "io_board",
        "dummy",
    }
)


# ---------------------------------------------------------------------- #
# Entity models                                                           #
# ---------------------------------------------------------------------- #


class Axis(BaseModel):
    """A kinematic axis. Owns the joints that drive it plus an
    optional endstop switch.

    An axis is wired to a switch via exactly one of two fields:

    * ``endstop`` — a string id reference into the top-level
      ``endstops[]`` array. The switch is a first-class entity
      shared with any other axis that also references the same id
      (one physical switch can serve multiple axes).
    * ``endstop_pin`` — an inline pin string, mirroring Klipper's
      ``endstop_pin:`` syntax. Provided for input compatibility with
      hand-edited ``hardware.json`` files; the compiler always
      converts this form into a top-level ``Endstop`` entity plus
      an ``endstop`` reference before emitting.

    ``position_endstop`` carries the axis position at which the
    switch fires (Klipper's ``position_endstop``); the runtime
    uses it during homing. ``position_max`` carries the axis
    travel limit (Klipper's ``position_max``). Both fields are
    axis-level because they describe motion in the axis
    coordinate frame, not per-motor scaling; multiple joints on
    one axis share the same values. ``endstop`` and ``endstop_pin``
    remain mutually exclusive — the model rejects a payload that
    sets both.

    Identification
    --------------
    An axis is identified by a string ``id`` (the canonical LinuxCNC
    letter — ``x``, ``y``, ``z``, ``a``, ...) and lists its
    constituent joints as ``joint_numbers: list[int]``. An empty
    ``joint_numbers`` list is allowed (axis with no joints at all);
    the cross-ref validator walks the list and finds nothing to
    resolve, which is the correct outcome.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    joint_numbers: list[int] = Field(default_factory=list)
    endstop: str | None = None
    endstop_pin: str | None = None
    position_min: float | None = None
    position_max: float | None = None
    position_endstop: float | None = None
    # Axis limits (mm/s, mm/s²) — the same values machine.ini's
    # ``[AXIS_*] MAX_VELOCITY``/``MAX_ACCELERATION`` get.
    max_velocity: float | None = None
    max_acceleration: float | None = None

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @model_validator(mode="after")
    def _validate_endstop_exclusive(self) -> "Axis":
        if self.endstop is not None and self.endstop_pin is not None:
            raise ValueError(
                f"Axis (id={self.id}) sets both "
                f"'endstop' and 'endstop_pin'; only one may be set."
            )
        return self


class Stepper(BaseModel):
    """One physical stepper drive. References its driver and pins.

    The pin fields are :data:`Optional` because the parser's
    :class:`Stepper` dataclass makes them optional — they are
    ``None`` when the user's Klipper config doesn't declare them.
    The model keeps the constraint "no extra fields" so the
    consumer can trust every field name, but doesn't reject
    partial configs (a separate ticket will surface the missing
    fields as a runtime error).

    Motion-envelope fields (``position_min``, ``position_max``,
    ``position_endstop``) live on :class:`Axis` — they describe
    travel in the axis coordinate frame, not per-motor scaling —
    so this record only carries the per-motor scaling/identity:
    ``joint_number`` (the LinuxCNC ``[JOINT_N]`` index), the
    driver reference, the three pin fields, ``microsteps``,
    ``rotation_distance``, and the optional ``homing_speed``.

    ``joint_number`` mirrors the LinuxCNC-side ``Joint.joint_number``
    (the index in the per-axis ``joints`` list, then across
    canonical axis letters X / Y / Z / A / ...). The number is
    stable across re-orderings of the source Klipper config — the
    generator walks the canonical axis letter order, not the
    source-declaration order — so the runtime can map a wire
    ``joint_number`` to a Remora stepgen channel
    (``remora.joint.{N}.scale`` etc.) deterministically.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    joint_number: int = Field(ge=0)
    driver: str | None = None
    # This joint's own home switch, when its stepper declared one
    # (directly, or via a separate ``[endstop_switch]`` section
    # referencing it) — usually the same id as its axis's ``endstop``,
    # but a dual-motor (gantry) axis whose second stepper carries a
    # distinct switch needs its own id here so each joint wires to its
    # own physical switch instead of sharing the axis's single one.
    # ``None`` for a joint whose stepper declared no switch of its own
    # (the common case).
    endstop: str | None = None
    step_pin: str | None = None
    dir_pin: str | None = None
    enable_pin: str | None = None
    microsteps: int | None = None
    rotation_distance: float | None = None
    # Motor steps per revolution (200 for a 1.8deg motor, 400 for a
    # 0.9deg one). Carried so the SCALE formula is reproducible from
    # this file alone instead of assuming the 200-step default.
    full_steps_per_rotation: int | None = None
    # Klipper's gear_ratio as one number (motor turns per output turn).
    gear_ratio: float | None = None
    homing_speed: float | None = None
    second_homing_speed: float | None = None
    homing_retract_dist: float | None = None
    homing_positive_dir: bool | None = None
    # Class-B (Remora) position-loop tuning — `setp remora.joint.N
    # .deadband` / `.pgain`. No class-A equivalent (no such loop to
    # tune); real values from the reference config, not invented
    # (`machine_config/example/ender3/ender3.hal`: `deadband` on
    # joint 2, `pgain` on joint 3).
    deadband: float | None = None
    pgain: float | None = None


class Driver(BaseModel):
    """A stepper driver chip (TMC2209, etc.)."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    type: str
    uart_pin: str | None = None
    run_current: float | None = None
    microsteps: int | None = None
    stealthchop_threshold: int | None = None
    interpolate: bool | None = None
    hold_current: float | None = None
    sense_resistor: float | None = None
    # sensorless homing: DIAG's MCU input, StallGuard threshold (SGTHRS)
    diag_pin: str | None = None
    stall_sensitivity: int | None = None


class Endstop(BaseModel):
    """A single physical endstop switch.

    Mirrors the Klipper source: just an id and a pin. The schema
    deliberately strips the previous ``type``, ``pos``, and
    ``stepper`` back-reference fields — the axis that hosts the
    switch already carries its position (``Axis.position_endstop``)
    and the behavioural tag is implicit from context (switches
    referenced by an axis are part of that axis's homing
    sequence).

    One ``Endstop`` can be referenced by multiple axes; the
    cross-reference validator walks every ``Axis.endstop`` to
    ensure the id resolves into this list, but it does not
    constrain how many axes may share the record.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    pin: str


class TemperatureSensor(BaseModel):
    """A single temperature sensor (thermistor, RTD, etc.).

    Lives in the ``temperature_sensors`` top-level list. The list
    name is the type discriminator — when pressure and flow sensors
    land later, they will live in their own lists and not share
    ids with this one.

    The list is intentionally separate from ``tools`` because
    temperature sensors can exist without an associated heater
    (CPU temp gauges, board-mounted RTDs) and need to surface on
    the chart regardless of whether anything heats them.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    pin: str
    type: str | None = None
    #: ``type: temperature_host`` only — the ``/sys/class/thermal``
    #: zone to read (BTT CB1: 2, the CPU; zone 0 is the GPU).
    thermal_zone: int | None = None


class Fan(BaseModel):
    """A single output fan — either operator/G-code commandable
    (``kind: "part"``, Klipper's ``[fan]``/``[fan_generic ...]``) or
    HAL-managed off a heater's own reading (``kind: "heater"``,
    Klipper's ``[heater_fan <name>]``) — never both
    (`.agent/component/fan.md`).

    ``max_power`` (0.0–1.0) is the PWM duty-cycle ceiling. The
    Remora board JSON uses an 8-bit ``pwm_max`` field; the
    runtime scales ``max_power`` to 0–255 before pushing the value into the
    firmware. Persisting the float here keeps the round-trip
    deterministic (no need to re-read ``config.txt`` to recover the
    duty-cycle cap). ``shutdown_speed`` is Klipper's own "duty on
    estop/shutdown" field — carried as data; not yet wired into a HAL
    safety circuit.

    The list is intentionally separate from ``tools`` because a
    standalone ``[fan]`` section (part cooling) does not need an
    operator-facing card in the ToolPanel — it just needs an
    addressable record so the temperature module can wire a fan
    onto a heater.

    ``heater``/``heater_temp``/``fan_speed`` are ``kind: "heater"``
    only: ``heater`` resolves into ``tools[].id`` (the heater this
    fan follows), ``heater_temp`` is the reading (°C) that turns it
    on, ``fan_speed`` the 0.0-1.0 speed it runs at once triggered.
    ``kind: "controller"`` ([controller_fan]) runs while the motors are
    enabled, ``kind: "temperature"`` ([temperature_fan]) follows its own
    sensor — both HAL-managed like ``heater``, never commandable.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    pin: str
    kind: Literal["part", "heater", "controller", "temperature"] = "part"
    max_power: float | None = None
    shutdown_speed: float | None = None
    # ---- kind: "heater" only ---------------------------------------- #
    heater: str | None = None
    heater_temp: float | None = None
    # ---- kind: "heater" / "controller": the speed when on --------- #
    fan_speed: float | None = None
    # ---- kind: "controller" ([controller_fan]): idle_speed for
    # idle_timeout s after the motors were disabled ------------------ #
    idle_speed: float | None = None
    idle_timeout: float | None = None
    # ---- kind: "temperature" ([temperature_fan], control: watermark):
    # max_speed above target_temp + max_delta, min_speed below
    # target_temp - max_delta; sensor: temperature_sensors[].id ------- #
    sensor: str | None = None
    target_temp: float | None = None
    max_delta: float | None = None
    min_speed: float | None = None
    max_speed: float | None = None


class Estop(BaseModel):
    """The machine's single E-stop component (`.agent/component/estop.md`).

    Both fields are optional — an empty ``estop`` object (``{}`` on
    the wire, both fields dropped by ``exclude_none``) is valid and
    is exactly what a UI-only machine emits: the operator's
    `webgui.estop` signal always reaches `halui.estop.activate`
    through a `oneshot` pulse regardless of hardware.
    :func:`build_hardware_json` is what actually enforces "exactly
    one ``[estop]``" on the source ``.cfg`` — this model stays
    ``Optional`` on :class:`HardwareJson` so a hand-crafted or
    pre-existing payload (this compiler's own test fixtures included)
    that never declared one still validates.
    """

    model_config = ConfigDict(extra="forbid")

    fault_pin: str | None = None
    out_pin: str | None = None


class OutputPin(BaseModel):
    """``[output_pin NAME]`` (`.agent/component/io_pins.md`)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    pin: str
    pwm: bool = False
    value: float = 0.0
    shutdown_value: float = 0.0
    cycle_time: float = Field(0.1, gt=0)
    scale: float = Field(1.0, gt=0)


class HalpinSet(BaseModel):
    """An input edge sets an ``[output_pin]`` to ``value``."""

    model_config = ConfigDict(extra="forbid")

    output: str
    value: float


class InputPin(BaseModel):
    """``[input_pin NAME]`` (`.agent/component/io_pins.md`)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    pin: str
    rising_ngc: str | None = None
    falling_ngc: str | None = None
    rising_halpin_set: list[HalpinSet] = Field(default_factory=list)
    falling_halpin_set: list[HalpinSet] = Field(default_factory=list)


class AnalogInput(BaseModel):
    """``[analog_input NAME]``: a generic ADC input (0..1, optionally scaled)
    on any MCU (``PC0`` on M8P, ``ams:PC5`` on an IO board)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    pin: str
    scale: float = 1.0
    offset: float = 0.0
    update_hz: int = Field(20, ge=1, le=200)


class BedMesh(BaseModel):
    """The machine's bed mesh (`.agent/component/bed_mesh.md`):
    ``probe_count`` is the probe grid as ``[x, y]`` points."""

    model_config = ConfigDict(extra="forbid")

    probe_count: list[int] = Field(default_factory=lambda: [3, 3])
    # Probing (`.agent/component/bed_mesh.md` § 5). ``mesh_min`` /
    # ``mesh_max``: the probed area, the X / Y limits when the profile
    # names none; ``probe_min_z``: how far down a probe move searches.
    mesh_min: list[float] | None = None
    mesh_max: list[float] | None = None
    speed: float = 50.0
    horizontal_move_z: float = 5.0
    probe_speed: float = 5.0
    probe_min_z: float = 0.0
    zero_reference_position: list[float] | None = None
    # adaptive mesh (BED_MESH_CALIBRATE ADAPTIVE=1; ``adaptive``: the print's own G29)
    adaptive_margin: float = 5.0
    adaptive: bool = False


class InputShaper(BaseModel):
    """``[input_shaper]``: per axis a shaper type and frequency (Hz, 0 =
    off) and the damping ratio, for the ``jointshape`` component."""

    model_config = ConfigDict(extra="forbid")

    freq_x: float = 0.0
    freq_y: float = 0.0
    type_x: Literal["zv", "mzv", "zvd", "ei"] = "mzv"
    type_y: Literal["zv", "mzv", "zvd", "ei"] = "mzv"
    damping_x: float = 0.1
    damping_y: float = 0.1


class SkewCorrection(BaseModel):
    """``[skew_correction]``: the XY skew factor (``SET_SKEW``)."""

    model_config = ConfigDict(extra="forbid")

    xy_factor: float = 0.0


class Adxl345(BaseModel):
    """``[adxl345]``: the accelerometer of the resonance test. Without
    ``cs_pin`` it is on the host's SPI (``spi_device``); with one, on a
    CAN node (``sclk_pin`` / ``mosi_pin`` / ``miso_pin``: ``None`` for the
    EBB42 / SB2209 defaults)."""

    model_config = ConfigDict(extra="forbid")

    spi_device: str = "/dev/spidev1.1"
    spi_speed: int = 5_000_000
    axes_map: str = "x,y,z"
    rate: int = 3200
    accel_per_hz: float = 75.0
    min_freq: float = 5.0
    max_freq: float = 133.0
    hz_per_sec: float = 1.0
    cs_pin: str | None = None
    sclk_pin: str | None = None
    mosi_pin: str | None = None
    miso_pin: str | None = None


class FirmwareRetraction(BaseModel):
    """``[firmware_retraction]`` (mm, mm/s): a slicer's bare G10 / G11."""

    model_config = ConfigDict(extra="forbid")

    retract_length: float = Field(0.0, ge=0)
    retract_speed: float = Field(20.0, gt=0)
    unretract_extra_length: float = Field(0.0, ge=0)
    unretract_speed: float = Field(10.0, gt=0)


class AdaptivePurge(BaseModel):
    """``[adaptive_purge]`` (mm, mm³/s): the purge line a file's
    ``LINE_PURGE`` becomes (the G-code converter, KAMP's names)."""

    model_config = ConfigDict(extra="forbid")

    purge_height: float = Field(0.8, gt=0)
    tip_distance: float = Field(0.0, ge=0)
    purge_margin: float = Field(10.0, ge=0)
    purge_amount: float = Field(30.0, gt=0)
    flow_rate: float = Field(12.0, gt=0)


class FilamentChange(BaseModel):
    """What ``M600`` does (mm, mm/s; ``park_x`` / ``park_y`` in machine
    coordinates)."""

    model_config = ConfigDict(extra="forbid")

    park_x: float = 0.0
    park_y: float = 0.0
    z_lift: float = 10.0
    unload_length: float = 50.0
    unload_speed: float = 10.0
    load_length: float = 50.0
    load_speed: float = 5.0
    purge_length: float = 20.0
    purge_speed: float = 2.0


class AmsSlotJson(BaseModel):
    """One slot of an AMS (``[ams_slot <n>]``): AMS node pins as the
    firmware takes them (``PB_4``; ``!`` invert, ``^`` / ``~`` pull) and
    its steps per mm."""

    model_config = ConfigDict(extra="forbid")

    index: int = Field(ge=0, le=3)
    step_pin: str
    dir_pin: str
    enable_pin: str | None = None
    sensor_pin: str | None = None
    steps_per_mm: float = Field(gt=0)


class IoStepperJson(BaseModel):
    """A motor on an ``[io_board]`` for macros (``[io_stepper <name>]``):
    ``motor_id`` is its number in ``o<io_move*>``, outside the AMS slots'."""

    model_config = ConfigDict(extra="forbid")

    id: str
    motor_id: int = Field(ge=4)
    step_pin: str
    dir_pin: str
    enable_pin: str | None = None
    steps_per_unit: float = Field(gt=0)
    accel: float = Field(ge=0)
    stop_sensor: str | None = None


class Ams(BaseModel):
    """The AMS filament unit (``[ams]``; mm, mm/s, s; machine coordinates).
    All motors and sensors route through ``[io_board]`` / other MCUs in HAL;
    ``ams_change.ngc`` reads the motion values from the INI's ``[AMS]``."""

    model_config = ConfigDict(extra="forbid")

    toolhead_sensor: str
    hub_sensor: str | None = None
    bowden_length: float = Field(gt=0)
    feed_speed: float = Field(gt=0)
    retract_speed: float = Field(gt=0)
    approach_length: float = Field(gt=0)
    approach_speed: float = Field(gt=0)
    unload_length: float = Field(gt=0)
    timeout: float = Field(gt=0)
    park_x: float
    park_y: float
    z_lift: float = Field(ge=0)
    cutter: bool = False
    cutter_start_x: float = 0.0
    cutter_start_y: float = 0.0
    cutter_end_x: float = 0.0
    cutter_end_y: float = 0.0
    cutter_speed: float = Field(gt=0)
    cut_retract: float = Field(ge=0)
    sensor_to_nozzle: float = Field(ge=0)
    load_speed: float = Field(gt=0)
    purge_length: float = Field(ge=0)
    purge_speed: float = Field(gt=0)
    accel: float = Field(ge=0)
    slots: list[AmsSlotJson] = Field(min_length=1, max_length=4)
    #: optional host pin driving an IO board's hardware eStop input
    enable_output: str | None = None
    #: optional name of an [analog_input] or [input_pin] buffer sensor
    buffer: str | None = None
    buffer_neutral: float = Field(0.5, ge=0, le=1)
    buffer_tension: float = Field(0.9, ge=0, le=1)
    buffer_speed: float = Field(10.0, gt=0)
    buffer_limit: float = Field(50.0, ge=0)
    feed_source: str | None = None
    feed_ratio: float = Field(1.0, ge=0.5, le=1.5)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @property
    def has_buffer(self) -> bool:
        return self.buffer is not None

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @property
    def slot_count(self) -> int:
        return len(self.slots)


class ZVirtualEndstop(BaseModel):
    """Z homes on the probe (``probe:z_virtual_endstop``): a probe move
    down over ``distance`` at ``speed``, back ``retract``, again at
    ``second_speed`` (mm, mm/s)."""

    model_config = ConfigDict(extra="forbid")

    speed: float
    second_speed: float
    retract: float
    distance: float


class SafeZHome(BaseModel):
    """Where X / Y go before Z homes (``x`` / ``y``, the nozzle), at
    ``speed`` mm/s, after a ``z_hop`` mm lift at ``z_hop_speed`` —
    ``[safe_z_home]``, or for a Z homing on the probe without it the bed
    centre with the probe over it."""

    model_config = ConfigDict(extra="forbid")

    x: float
    y: float
    speed: float = 50.0
    z_hop: float = 0.0
    z_hop_speed: float = 15.0


class HomingOverride(BaseModel):
    """The machine's homing routine (`.agent/component/homing_override.md`).
    ``gcode`` is the routine (``G28 <axes>`` homes, other lines are
    MDI), ``axes`` the axis letters whose home button runs it."""

    model_config = ConfigDict(extra="forbid")

    gcode: str
    axes: str = ""
    #: Axes without a switch (an extruder) the routine does not home;
    #: homed in place after it.
    home_in_place: list[str] = Field(default_factory=list)


class Led(BaseModel):
    """A WS2812 / SK6812 LED chain (`.agent/component/neopixel.md`).
    ``segments``: ``[first, count]`` per colour channel (LEDs from 1);
    ``initial``: RED, GREEN, BLUE, WHITE (0-1) at start."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    pin: str
    chain_count: int = Field(1, ge=1, le=64)
    color_order: str = "GRB"
    segments: list[list[int]] = Field(default_factory=list)
    initial: list[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0])


class ZTilt(BaseModel):
    """Leveling a multi-motor Z axis (`.agent/component/z_tilt.md`).
    ``joints`` are the Z joints, one per ``z_positions`` entry."""

    model_config = ConfigDict(extra="forbid")

    z_positions: list[list[float]]
    points: list[list[float]]
    joints: list[int]
    speed: float = 50.0
    horizontal_move_z: float = 5.0
    probe_speed: float = 5.0
    probe_min_z: float = 0.0
    retries: int = 0
    retry_tolerance: float = 0.0
    max_adjust: float = 5.0


class Probe(BaseModel):
    """The machine's single touch-probe component (`.agent/component/probe.md`).

    One field, ``pin`` — the digital input the probe switch is wired
    to (``motion.probe-input`` on the HAL side). Unlike :class:`Estop`,
    genuinely optional at the whole-object level: ``HardwareJson.probe``
    is ``None`` for a machine with no touch probe, and that is not an
    error — there's no UI-driven fallback the way E-stop has.
    """

    model_config = ConfigDict(extra="forbid")

    pin: str | None = None
    x_offset: float | None = None
    y_offset: float | None = None
    z_offset: float | None = None
    #: Two-pass probing (services.motion.Probing): the slow pass's speed
    #: (mm/s, 0 = one pass) and start above the first trigger (mm).
    second_speed: float | None = None
    second_retract: float | None = None


class ToolLengthSensor(BaseModel):
    """The tool-length sensor / tool setter (`.agent/component/probe.md`).

    One field, ``pin``. ``HardwareJson.tool_length_sensor`` is ``None``
    when the machine has none. In HAL it is OR-ed with the probe into
    ``motion.probe-input``.
    """

    model_config = ConfigDict(extra="forbid")

    pin: str | None = None


class McuInfo(BaseModel):
    """A single MCU record exposed in ``hardware.json``.

    The list is a transparency surface — consumers querying the
    hardware contract can see what ``[mcu]`` / ``[mcu NAME]``
    sections the source profile declared, the transport each one
    targets, and any operator-set board name. The runtime does NOT
    branch on this list (the existing single-remora assumption still
    holds); the field exists so the editor / dashboard can render
    the multi-MCU story the moment the multi-board future lands.

    ``id`` is the section header's object name (``"mcu"`` for the
    bare ``[mcu]`` form, ``"a"`` for ``[mcu a]``); it doubles as a
    pin-qualifier prefix in the source syntax.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    connection: Literal[
        "vfd_rs485",
        "rs485",
        "remora-spi",
        "remora-eth",
        "remora-can",
        "parallelport",
        "ethercat",
        "usb_arduino",
        "io_board",
        "dummy",
    ]
    interface: str | None = None
    board: str | None = None
    # Modbus serial settings — present only on vfd_rs485/rs485 MCUs
    # that declared them. The vfdmod router applies the documented
    # defaults (9600 / 1 / none) when these are absent.
    baud_rate: int | None = None
    node_id: int | None = None
    parity: Literal["none", "even", "odd"] | None = None
    # A pin on the Remora board itself (firmware "Reset Pin" module) —
    # present only on remora-spi/remora-eth MCUs that declared one.
    # Real firmware field, not invented: see `mcu_spi_remora.md`.
    board_reset_pin: str | None = None
    # Host side of a remora-spi link — the `loadrt remora-spi`
    # parameters, present only when declared (`reset_pin` is a host
    # GPIO; `spi_freq` / `spi_clk_div` are exclusive); `sync_config:
    # false` drops the `remora-upload --sync` line. `mcu_spi_remora.md` § 3.
    spi_freq: int | None = None
    spi_clk_div: int | None = None
    pru_base_freq: int | None = None
    # The driver's step rate limit when it differs from the base thread
    # (firmware step timer); None: PRU_base_freq.
    step_rate: int | None = None
    spi_cs_pin: str | None = None
    spi_cs_chip: str | None = None
    reset_pin: str | None = None
    reset_chip: str | None = None
    sync_config: bool | None = None
    # The board's MCU family, derived from `board` by the parser
    # (`chip_for_board`): "lpc17xx" (SKR v1.3 / v1.4, MKS SBASE, ...) loads
    # remora_lpc and has no SD-card config sync; None: STM32 (remora-spi).
    chip: Literal["stm32", "lpc17xx"] | None = None
    # CAN — a remora-spi hub's `can_bitrate` / `can_status_bit`, a
    # remora-can node's `canbus_uuid` / `can_node` / `can_hub` /
    # `mandatory`; present only when declared.
    can_bitrate: int | None = None
    can_status_bit: int | None = Field(default=None, ge=0, le=15)
    canbus_uuid: str | None = Field(default=None, pattern=r"^[0-9a-f]{12}$")
    can_node: int | None = Field(default=None, ge=1, le=15)
    can_hub: str | None = None
    mandatory: bool | None = None


# ---------------------------------------------------------------------- #
# Tools                                                                   #
# ---------------------------------------------------------------------- #


# The tool type literal is the runtime discriminator. Each value
# maps to a specific operator-facing card in the frontend's
# ToolPanel:
#
# * ``extruder``        — heat + motion (heater + stepper + filament).
# * ``spindle_digital`` — VFD driven by live net signals; RPM feedback.
# * ``spindle_analog``  — VFD driven by 0–10 V PWM; no RPM feedback.
# * ``heated_bed``      — heat only (heater + sensor).
# * ``laser``           — reserved for a future laser driver; no
#                          compiler emits it yet.
ToolType = Literal[
    "extruder", "spindle_digital", "spindle_analog", "heated_bed", "laser"
]


class Tool(BaseModel):
    """An operator-facing tool — anything the dashboard can command.

    Replaces the v2 ``heaters`` list. ``extruder`` and ``heated_bed``
    entries fold in the fields the old ``Heater`` record carried
    (``heater_pin``, ``control``, ``min_temp``, ``max_temp``) plus
    string references into the separate ``temperature_sensors`` and
    ``fans`` lists. ``spindle_digital`` and ``spindle_analog``
    entries carry their own HAL-facing pin fields (``run_pin`` etc.
    for the digital path, ``pwm_pin`` / ``enable_pin`` for the analog
    path) plus the shared ``min_rpm`` / ``max_rpm`` clamps.

    The ``name`` field is the operator-facing label (chip text in
    the ToolPanel header). ``id`` is the canonical machine handle
    — same namespace policy as every other top-level list.

    Cross-references resolve into the matching top-level list by
    parent-list discriminator — ``sensor`` into
    ``temperature_sensors[].id``, ``fan`` into ``fans[].id``. No
    cross-reference exists for the spindle HAL pins — a digital
    spindle's pins (``run_pin`` etc.) are ``[modifiers][mcu:]pin``
    strings the HAL compiler routes, exactly like a stepper's
    ``step_pin`` (`.agent/component/README.md` § 1), not ids into
    another list.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    name: str | None = None
    type: ToolType

    # ---- SpindleDigital shared (digital + analog) ------------------------ #
    min_rpm: float | None = None
    max_rpm: float | None = None

    # ---- SpindleDigital analog only --------------------------------------- #
    pwm_pin: str | None = None
    enable_pin: str | None = None

    # ---- SpindleDigital digital only -------------------------------------- #
    # Pins, not a protocol (`.agent/component/digital_spindle.md`):
    # the `<mcu_id>:` prefix on each pin says which controller (a VFD
    # on RS-485, an EtherCAT drive, ...) carries it. The runtime never
    # reads these — ``SpindleDigitalMapper`` addresses the tool by a
    # fixed HAL naming convention off its ``id`` suffix instead; these
    # exist purely as routing data for the HAL compiler.
    spindle_number: int | None = None
    rpm_scale: float | None = None
    run_pin: str | None = None
    reverse_pin: str | None = None
    speed_pin: str | None = None
    speed_fb_pin: str | None = None
    at_speed_pin: str | None = None
    fault_pin: str | None = None
    is_connected_pin: str | None = None
    error_count_pin: str | None = None

    # ---- Heating (extruder + heated_bed) --------------------------- #
    # ``sensor`` resolves into ``temperature_sensors[].id``;
    # ``fan`` resolves into ``fans[].id``. Both are optional —
    # a profile that declares a heater without a sensor / fan is
    # still valid hardware.json; the ToolPanel just renders no
    # feedback tiles for it.
    sensor: str | None = None
    heater_pin: str | None = None
    fan: str | None = None
    control: str | None = None
    min_temp: float | None = None
    max_temp: float | None = None

    # PID gains for ``control: "pid"``. Carried for the HAL compiler,
    # which emits them as the loop's INI section
    # (``[EXT0] PID_KP`` etc. — see .agent/component/heater.md). The UI
    # never shows them; they are here so no information is lost between
    # the source .cfg and this file.
    pid_kp: float | None = None
    pid_ki: float | None = None
    pid_kd: float | None = None
    # Klipper's ``max_power`` (0.0-1.0): ``PID_CVMAX`` / the watermark
    # duty, as a percentage of it. ``None``: full power.
    max_power: float | None = None

    # ---- Extruder-only ---------------------------------------------- #
    # Klipper's cold-extrusion guard (°C): no extruder move below it
    # (``ColdExtrusionGuard``). ``None``: the default 170.
    min_extrude_temp: float | None = None
    # Klipper's pressure advance (mm per mm/s) and smoothing (s); the
    # extruder component's starting value (SET_PRESSURE_ADVANCE changes it).
    pressure_advance: float | None = None
    pressure_advance_smooth_time: float | None = None
    filament_diameter: float | None = None
    nozzle_diameter: float | None = None


# ---------------------------------------------------------------------- #
# Root model                                                              #
# ---------------------------------------------------------------------- #


class HardwareJson(BaseModel):
    """The canonical ``hardware.json`` v2 root model.

    The ``version`` field is the contract surface: changing the
    numeric major (or any breaking field shape) requires a new
    version. The cross-reference validator runs once after the
    model is constructed to enforce every ``*_id``-style reference
    resolves into the right list.

    The ``heaters`` list was folded into ``tools`` in this revision
    — every former heater is now a ``Tool`` entry with
    ``type="extruder"`` or ``type="heated_bed"``. ``temperature_sensors``
    and ``fans`` remain separate top-level lists so sensors / fans
    that are not bound to a tool can still appear.
    """

    model_config = ConfigDict(extra="forbid")

    # "2.1" stays accepted so machines generated before the
    # losslessness pass still validate; new output is tagged "2.2".
    version: Literal["2.1", "2.2"] = "2.2"
    machine: str
    source: str
    kinematics: str
    hal_type: str

    # Machine-wide motion envelope from the profile's ``[machine]``
    # section. Feeds ``[TRAJ] MAX_LINEAR_VELOCITY`` /
    # ``MAX_LINEAR_ACCELERATION``; previously parsed and discarded.
    max_velocity: float | None = None
    max_accel: float | None = None
    # Z-specific envelope, separate from the above — a real CNC's Z
    # axis (fighting gravity, usually a leadscrew) is almost always
    # far slower than X/Y. Applied per-joint by
    # ``AxisBuilder._printer_z_velocity``/``_printer_z_accel``; carried
    # here too purely so the declared machine-wide value round-trips
    # into hardware.json like every other parsed field.
    max_z_velocity: float | None = None
    max_z_accel: float | None = None

    # The machine's single E-stop component. ``None`` only for a
    # payload built before this field existed (or a hand-crafted test
    # fixture) — every payload ``build_hardware_json`` emits carries
    # one, even if both pins are unset. See :class:`Estop`.
    estop: "Estop | None" = None

    # The machine's single touch-probe component. ``None`` for a
    # machine with no touch probe at all — unlike ``estop``, this is
    # the normal case, not something ``build_hardware_json`` enforces
    # against. See :class:`Probe`.
    probe: "Probe | None" = None

    # ``None`` for a machine without ``[bed_mesh]``. See :class:`BedMesh`.
    bed_mesh: "BedMesh | None" = None
    # [firmware_retraction] (the G-code converter's G10 / G11) and what
    # M600 does (machine.ini [FILAMENT_CHANGE], m600.ngc): mm and mm/s.
    firmware_retraction: "FirmwareRetraction | None" = None
    # [input_shaper] / skew / [adxl345]: the jointshape component on X / Y
    # and the resonance test (ResonanceService).
    input_shaper: "InputShaper | None" = None
    skew_correction: "SkewCorrection | None" = None
    adxl345: "Adxl345 | None" = None
    filament_change: "FilamentChange | None" = None
    # [adaptive_purge]: the G-code converter's LINE_PURGE (every machine
    # with an extruder; the defaults without the section).
    adaptive_purge: "AdaptivePurge | None" = None
    # [ams]: the AMS filament unit (services/filament, M640).
    ams: "Ams | None" = None

    # ``None`` without ``[homing_override]``. See :class:`HomingOverride`.
    homing_override: "HomingOverride | None" = None

    # ``None`` without ``[z_tilt]``. See :class:`ZTilt`.
    z_tilt: "ZTilt | None" = None

    # Z homes on the probe (``probe:z_virtual_endstop``): speed,
    # second_speed (mm/s), retract, distance (mm). ``None``: a Z switch.
    z_virtual_endstop: "ZVirtualEndstop | None" = None

    # Where X / Y go before Z homes. ``None``: Z homes where it stands.
    safe_z_home: "SafeZHome | None" = None

    # ``[neopixel NAME]`` chains, in declaration order. See :class:`Led`.
    leds: list[Led] = Field(default_factory=list)

    # ``[output_pin NAME]`` / ``[input_pin NAME]`` / ``[analog_input NAME]``, in declaration order.
    output_pins: list[OutputPin] = Field(default_factory=list)
    input_pins: list[InputPin] = Field(default_factory=list)
    io_steppers: list[IoStepperJson] = Field(default_factory=list)
    analog_inputs: list[AnalogInput] = Field(default_factory=list)

    # The tool-length sensor. ``None`` when the machine has none. See
    # :class:`ToolLengthSensor`.
    tool_length_sensor: "ToolLengthSensor | None" = None

    axes: list[Axis] = Field(default_factory=list)
    joints: list[Stepper] = Field(default_factory=list)
    drivers: list[Driver] = Field(default_factory=list)
    endstops: list[Endstop] = Field(default_factory=list)
    # ``tools`` replaces the old ``heaters`` list. The cross-reference
    # validator enforces ``tool.sensor`` and ``tool.fan`` resolve
    # into ``temperature_sensors[].id`` / ``fans[].id`` respectively.
    tools: list[Tool] = Field(default_factory=list)
    temperature_sensors: list[TemperatureSensor] = Field(default_factory=list)
    fans: list[Fan] = Field(default_factory=list)
    # Multi-MCU inventory declared by the source profile. Optional
    # on the wire for back-compat with v2 consumers that didn't have
    # multi-MCU support; new emitters always populate it. Field is
    # additive (no cross-reference resolution needed) and stays
    # inside the v2 envelope.
    mcus: list["McuInfo"] = Field(default_factory=list)
    # ``[duplicate_pin_override]``'s allowlist, normalised to
    # ``"<mcu_id>:<pin_id>"`` strings — an operator-declared exception
    # to the HAL compiler's pin-conflict guard (`.agent/component/
    # README.md` § 3). Empty for a profile that declares none.
    duplicate_pin_overrides: list[str] = Field(default_factory=list)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @model_validator(mode="after")
    def _validate_references(self) -> "HardwareJson":
        """Enforce every reference resolves into the right list.

        The check is run after the model is constructed so the
        per-field validators (id pattern, enums, etc.) have already
        failed-fast on the obvious problems. What's left is the
        graph-level consistency.
        """
        errors: list[str] = []

        # IDs are unique within each top-level list, including ``axes``
        # (axis ids are canonical LinuxCNC letters: ``x``, ``y``,
        # ``z``, ``a``, ...).
        for list_attr in (
            "axes",
            "joints",
            "drivers",
            "endstops",
            "tools",
            "temperature_sensors",
            "fans",
        ):
            self._check_unique_ids(list_attr, errors)

        # Reference lookup tables — ``{id: index}`` for fast checks.
        # ``joint_numbers_idx`` is the integer-keyed counterpart used
        # by the axis ``joint_numbers`` cross-reference check below.
        drivers_idx = {d.id: i for i, d in enumerate(self.drivers)}
        sensors_idx = {
            s.id: i for i, s in enumerate(self.temperature_sensors)
        }
        fans_idx = {f.id: i for i, f in enumerate(self.fans)}
        tools_idx = {t.id: i for i, t in enumerate(self.tools)}
        endstops_idx = {e.id: i for i, e in enumerate(self.endstops)}
        joint_numbers_idx = {
            j.joint_number: j.id for j in self.joints
        }

        # Every axis.joint_numbers[i] must exist in joints[] as a
        # joint_number; every ``axis.endstop`` must resolve into the
        # top-level ``endstops[]`` list. ``axis.endstop_pin`` is a
        # free-form pin string and does NOT require a matching
        # record (it is the inline Klipper form). Mutual exclusion
        # between ``endstop`` and ``endstop_pin`` lives on
        # :meth:`Axis._validate_endstop_exclusive`.
        for axis in self.axes:
            for jn in axis.joint_numbers:
                if jn not in joint_numbers_idx:
                    errors.append(
                        f"Axis (id={axis.id}) "
                        f"references unknown joint_number '{jn}'."
                    )
            if axis.endstop is not None and axis.endstop not in endstops_idx:
                errors.append(
                    f"Axis (id={axis.id}) references "
                    f"unknown endstop '{axis.endstop}'."
                )

        # Every joint.driver must exist in drivers[]. Synthesised
        # extruder joints have ``driver: None`` because the extruder
        # lives on the same driver chips as the Cartesian steppers
        # and the ``drivers[]`` list only enumerates motor-driver
        # chips — the extruder's stepgen is wired from
        # ``joint.step_pin`` directly.
        for joint in self.joints:
            if joint.driver is None:
                continue
            if joint.driver not in drivers_idx:
                errors.append(
                    f"Joint '{joint.id}' references unknown driver "
                    f"'{joint.driver}'."
                )

        # Every joint.endstop must resolve into endstops[], same rule
        # as axis.endstop above — a joint's own switch reference (the
        # gantry-squaring case) is just as real a cross-reference.
        for joint in self.joints:
            if joint.endstop is not None and joint.endstop not in endstops_idx:
                errors.append(
                    f"Joint '{joint.id}' references unknown endstop "
                    f"'{joint.endstop}'."
                )

        # ``joint_number`` must be unique across the ``joints`` list —
        # the runtime maps the number to a Remora stepgen channel
        # (``remora.joint.{N}.*``), so two joints sharing a number
        # would collide at runtime.
        seen_joint_numbers: dict[int, str] = {}
        for joint in self.joints:
            other = seen_joint_numbers.get(joint.joint_number)
            if other is not None:
                errors.append(
                    f"Duplicate joint_number '{joint.joint_number}' "
                    f"on joints '{other}' and '{joint.id}'."
                )
            else:
                seen_joint_numbers[joint.joint_number] = joint.id

        # v2.1's per-axis primary ``joint_number`` uniqueness is
        # dropped here — axis identity is now the string ``id`` and
        # ``_check_unique_ids`` above already rejected duplicates
        # on that field. The runtime still enforces joint-number
        # uniqueness across ``joints[]`` for the Remora stepgen
        # mapping (see ``seen_joint_numbers`` below).

        # Every tool.sensor must exist in temperature_sensors[].
        # A pressure sensor is not a temperature sensor even if the
        # pin matches — the parent list is the type discriminator.
        # Similarly, ``tool.fan`` must exist in fans[].
        for tool in self.tools:
            if tool.sensor is not None and tool.sensor not in sensors_idx:
                errors.append(
                    f"Tool '{tool.id}' references unknown temperature "
                    f"sensor '{tool.sensor}'."
                )
            if tool.fan is not None and tool.fan not in fans_idx:
                errors.append(
                    f"Tool '{tool.id}' references unknown fan "
                    f"'{tool.fan}'."
                )

        # A ``kind: "heater"`` fan's ``heater`` must resolve into
        # ``tools[]`` — the HAL chain reads that heater's own sensor,
        # so an unresolved reference means nothing to gate on.
        for fan in self.fans:
            if fan.heater is not None and fan.heater not in tools_idx:
                errors.append(
                    f"Fan '{fan.id}' references unknown heater "
                    f"'{fan.heater}'."
                )

        if errors:
            # Raise as a single ValueError so the consumer gets the
            # full list in one shot instead of fixing them one at a time.
            raise ValueError(
                "hardware.json reference validation failed:\n  - "
                + "\n  - ".join(errors)
            )
        return self

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    def _check_unique_ids(self, list_attr: str, errors: list[str]) -> None:
        seen: dict[str, int] = {}
        for i, entity in enumerate(getattr(self, list_attr)):
            eid = entity.id
            if eid in seen:
                errors.append(
                    f"Duplicate id '{eid}' in {list_attr} "
                    f"(indices {seen[eid]} and {i})."
                )
            else:
                seen[eid] = i


# ---------------------------------------------------------------------- #
# Round-trip helpers                                                       #
# ---------------------------------------------------------------------- #


# @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
def model_validate(data: Any) -> HardwareJson:
    """Validate ``data`` against :class:`HardwareJson` and return the model.

    Thin wrapper so callers don't need to import the class
    directly. The cross-reference validator runs as part of the
    standard Pydantic validation cycle.
    """

    return HardwareJson.model_validate(data)


# @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
def to_dict(model: HardwareJson) -> dict[str, Any]:
    """Serialise the model to a JSON-compatible dict."""

    return model.model_dump(mode="json", exclude_none=True)


# Forward-reference resolution safety net.
#
# ``HardwareJson.mcus`` is declared with the string annotation
# ``list["McuInfo"]`` (because ``from __future__ import annotations``
# is in effect at the top of this module). Pydantic v2 normally
# resolves forward refs lazily on first use — which works for
# :meth:`model_validate` and :meth:`model_dump` — but FastAPI's
# OpenAPI generator walks the model graph via
# :func:`model_json_schema`, a slightly different code path that has
# historically left unresolved forward refs as opaque ``Any`` entries
# (or, with older Pydantic builds, raised a cryptic lookup error).
#
# Calling :meth:`model_rebuild` here after every referenced class
# is defined forces the resolution now, against the module's
# :data:`globals`, so the OpenAPI generator sees a fully-resolved
# schema even when nothing else in the package has been imported
# yet at the moment FastAPI's app constructor wires its routes.
# The call is idempotent under Pydantic v2.
HardwareJson.model_rebuild(force=True)


__all__ = [
    "Adxl345",
    "Axis",
    "AdaptivePurge",
    "FilamentChange",
    "Ams",
    "FirmwareRetraction",
    "InputShaper",
    "SkewCorrection",
    "ZVirtualEndstop",
    "SafeZHome",
    "Driver",
    "Endstop",
    "Estop",
    "Fan",
    "HardwareJson",
    "McuInfo",
    "BedMesh",
    "AnalogInput",
    "InputPin",
    "OutputPin",
    "Probe",
    "Stepper",
    "TemperatureSensor",
    "ToolLengthSensor",
    "Tool",
    "ToolType",
    "model_validate",
    "to_dict",
]