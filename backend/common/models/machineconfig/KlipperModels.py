"""Klipper-side data model.

Dataclasses produced by :mod:`backend.MachineConfigParser`
from a Klipper ``.cfg`` source. Every type here describes a piece of the
*input* configuration; the LinuxCNC-side mirror lives in
:mod:`.LinuxCNCModels`.

Keeping the two sides in separate files makes the one-to-many
relationship between an :class:`~.LinuxCNCModels.Axis` and its
list of :class:`~.LinuxCNCModels.Joint` objects explicit — a
single Klipper stepper (or several) flows through one joint; the
axis is the LinuxCNC-level grouping that owns the list.

Heater extraction onto ``hardware.json`` is its own concern; see
:mod:`backend.services.machineconfig.HeaterExtractor`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal


ConnectionType = Literal[
    "rs485",
    "vfd_rs485",
    "remora-spi",
    "remora-eth",
    "remora-can",
    "parallelport",
    "ethercat",
    "usb_arduino",
    "io_board",
    "dummy",
]


# @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
def connection_to_hal_type(connection: ConnectionType) -> str:
    """Map a ``ConnectionType`` to the legacy ``hal_type`` discriminator.

    The HAL generator historically selected its template via a
    ``hal_type`` of ``"remora"`` or ``"parallel"``. The multi-MCU
    world uses the richer ``connection`` vocabulary; this helper
    collapses it back to the original two-value discriminator so the
    HAL generator keeps working without changes.

    * ``remora-spi`` / ``remora-eth`` -> ``"remora"``
    * ``parallelport`` / ``rs485`` / ``vfd_rs485`` / ``ethercat`` /
      ``usb_arduino`` / ``dummy`` -> ``"parallel"``
      (the legacy generator only knew "parallel"; the new
      transports land in the parallel-mode template until a
      dedicated renderer is added).
    """
    if connection in {"remora-spi", "remora-eth", "remora-can"}:
        return "remora"
    return "parallel"


@dataclass(slots=True)
class Printer:
    """Cartesian machine-wide motion settings.

    ``max_z_velocity``/``max_z_accel`` are separate from
    ``max_velocity``/``max_accel`` because a real CNC's Z axis
    (fighting gravity, usually a leadscrew rather than a belt) almost
    always needs a much lower speed/accel ceiling than X/Y — see
    :meth:`AxisBuilder._printer_z_velocity` for the fallback when
    neither this nor the Z stepper's own ``max_velocity`` is set.
    """

    kinematics: Literal["cartesian", "corexy"] = "cartesian"
    max_velocity: float | None = None
    max_accel: float | None = None
    max_z_velocity: float | None = None
    max_z_accel: float | None = None


@dataclass(slots=True)
class Stepper:
    """One axis stepper and its directly configured limit switch.

    A Klipper profile can declare more than one :class:`Stepper` per
    axis (e.g. ``[stepper_y]`` and ``[stepper_y1]``); each lives as
    its own :class:`Stepper` keyed by section name on the parent
    :class:`MachineConfigGraph`. The downstream
    :class:`~.LinuxCNCModels.AxisBuilder` decides whether multiple
    steppers on one axis become multiple joints (dual-motor Y) or
    merge into a single joint.
    """

    axis: str
    step_pin: str | None = None
    dir_pin: str | None = None
    enable_pin: str | None = None
    rotation_distance: float | None = None
    microsteps: int | None = None
    # Motor steps per revolution. Overrides the 200-step assumption in
    # AxisBuilder's SCALE formula — a 0.9deg motor is 400.
    full_steps_per_rotation: int | None = None
    endstop_pin: str | None = None
    position_endstop: float | None = None
    position_min: float | None = None
    position_max: float | None = None
    homing_speed: float | None = None
    second_homing_speed: float | None = None
    homing_retract_dist: float | None = None
    #: Klipper's ``homing_positive_dir``; ``None``: from which end of
    #: travel ``position_endstop`` is at.
    homing_positive_dir: bool | None = None
    #: ``gear_ratio: 50:17`` as the product of its ratios (motor turns per
    #: output turn); ``None``: no gearing.
    gear_ratio: float | None = None
    # Class-B (Remora) position-loop tuning: `setp remora.joint.N
    # .deadband` / `.pgain`. Real reference values, not invented —
    # `machine_config/example/ender3/ender3.hal` sets `deadband` on
    # joint 2 and `pgain` on joint 3. No class-A equivalent (no such
    # loop to tune).
    deadband: float | None = None
    pgain: float | None = None
    endstops: list["EndstopSwitch"] = field(default_factory=list, repr=False)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @property
    def section_name(self) -> str:
        """Return the source section name for this stepper."""

        return f"stepper_{self.axis}"


@dataclass(slots=True)
class EndstopSwitch:
    """A named secondary switch linked to its target :class:`Stepper`."""

    name: str
    stepper: Stepper
    pin: str | None = None
    position: float | None = None
    type: Literal["limit", "trigger"] = "limit"


@dataclass(slots=True)
class Heater:
    """A temperature-controlled heater with sensor and (optional) PID config.

    Common base for extruders and beds. The ``name`` field is the
    canonical hardware.json heater name produced by
    :func:`backend.services.machineconfig.HeaterExtractor.derive_heater_name`
    and is set by the parser, not by the section author.

    Required fields (``heater_pin``, ``sensor_pin``, ``control``)
    are still typed as optional because the parser emits them after
    validation, but missing values cause a parse error before the
    heater is constructed.
    """

    name: str = ""
    heater_pin: str | None = None
    sensor_type: str | None = None
    sensor_pin: str | None = None
    control: str | None = None
    pid_Kp: float | None = None
    pid_Ki: float | None = None
    pid_Kd: float | None = None
    min_temp: float | None = None
    max_temp: float | None = None
    #: Klipper's ``max_power`` (0.0-1.0): the heater's duty-cycle ceiling.
    max_power: float | None = None


@dataclass(slots=True)
class Extruder(Heater):
    """Extruder is-a :class:`Heater` plus a stepper + filament drive.

    Every extruder section in a Klipper config must provide the
    heater fields (``heater_pin``, ``sensor_pin``, ``control``) as
    well as the stepper fields. The parser enforces the heater
    requirement; the stepper fields remain optional because Klipper
    allows standalone extruder-like sections for some toolheads.
    """

    step_pin: str | None = None
    dir_pin: str | None = None
    enable_pin: str | None = None
    microsteps: int | None = None
    rotation_distance: float | None = None
    full_steps_per_rotation: int | None = None
    gear_ratio: float | None = None
    #: Klipper's cold-extrusion guard (°C); ``None``: the default 170.
    min_extrude_temp: float | None = None
    #: Klipper's pressure advance (mm per mm/s) and its smoothing (s).
    pressure_advance: float = 0.0
    pressure_advance_smooth_time: float = 0.040
    nozzle_diameter: float | None = None
    filament_diameter: float | None = None
    #: Klipper's limits for extruder-only moves (retract, unretract,
    #: loading), mm/s and mm/s^2, and the cross section their defaults come
    #: from (mm^2); ``None``: Klipper's defaults (AxisBuilder).
    max_extrude_only_velocity: float | None = None
    max_extrude_only_accel: float | None = None
    max_extrude_cross_section: float | None = None


@dataclass(slots=True)
class SpindleAnalog:
    """Analog (PWM + enable) spindle.

    Carries the physical MCU pins that the config.txt generator
    turns into a Remora PWM module, plus the RPM clamp range.
    """

    pwm_pin: str | None = None
    enable_pin: str | None = None
    max_rpm: float | None = None
    min_rpm: float | None = None


@dataclass(slots=True)
class SpindleDigital:
    """Digital (RS-485 / EtherCAT / vfdmod) spindle — pins, not a protocol.

    Declares **pins** like any other component
    (`.agent/component/digital_spindle.md`); the `<mcu_id>:` prefix on
    each pin says which controller carries it (a VFD on RS-485, an
    EtherCAT drive, ...) and that MCU's router mapper is the only
    place that knows how the pin becomes real HAL. This replaced the
    earlier ``*_signal`` shape, which named already-resolved HAL
    signals directly and so could never be routed to an MCU.
    """

    max_rpm: float | None = None
    min_rpm: float | None = None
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


@dataclass(slots=True)
class TMC2209:
    """TMC2209 stepper driver configuration."""

    stepper: str  # linked stepper section name (e.g. "stepper_x")
    uart_pin: str | None = None
    run_current: float | None = None
    stealthchop_threshold: int | None = None
    microsteps: int | None = None
    interpolate: bool | None = None
    hold_current: float | None = None
    sense_resistor: float | None = None
    #: Sensorless homing: the MCU input the driver's DIAG drives, and its
    #: StallGuard threshold (0 … 255, higher = more sensitive).
    diag_pin: str | None = None
    driver_sgthrs: int | None = None


@dataclass(slots=True)
class Fan:
    """A standalone PWM-controlled fan.

    Klipper's ``[fan]`` and ``[fan_generic]`` sections map to this
    dataclass. The ``name`` field is the canonical id derived from
    the section header (``[fan]`` -> ``"fan"``,
    ``[fan_generic part_cooling]`` -> ``"fan_generic_part_cooling"``)
    via :func:`backend.services.machineconfig.derive_fan_name`
    and is set by the parser, not by the section author.

    Required field ``pin`` is typed as optional because the parser
    emits it after validation; missing values raise a parse error
    before the fan is constructed.

    Optional ``max_power`` (0.0–1.0) controls the ``PWM Max`` value
    in the Remora board JSON. The runtime clamps it to 1.0 and
    scales it to 8-bit (0–255) so a Klipper ``max_power: 0.5`` ends
    up as ``PWM Max: 128``.

    ``shutdown_speed`` (0.0–1.0) is Klipper's own "duty on estop/
    shutdown" field — ingested as data today; not yet wired into a
    HAL safety circuit (`.agent/component/fan.md`).
    """

    name: str = ""
    pin: str | None = None
    max_power: float | None = None
    shutdown_speed: float | None = None


@dataclass(slots=True)
class HeaterFan:
    """A fan the HAL manages automatically off a heater's own reading —
    never operator/G-code commandable (`.agent/component/fan.md` §
    "kind: heater"). Klipper's real ``[heater_fan <name>]`` section;
    distinct from a heater's own optional ``fan:`` reference (a plain
    passthrough SP channel the operator drives).

    ``heater`` is the *raw* Klipper heater section name (e.g.
    ``"extruder"``, Klipper's own default when omitted) — resolving
    it to this compiler's canonical tool id (``"heater_extruder"``)
    is `hardware_json_generator`'s job, the same layer that resolves
    every other cross-reference.
    """

    name: str = ""
    pin: str | None = None
    max_power: float | None = None
    shutdown_speed: float | None = None
    heater: str = "extruder"
    heater_temp: float | None = None
    fan_speed: float | None = None


@dataclass(slots=True)
class ControllerFan:
    """Klipper's ``[controller_fan <name>]``: a fan that runs while the
    motors are enabled (the stepper drivers' cooling), ``fan_speed``
    then, ``idle_speed`` for ``idle_timeout`` s after they were disabled,
    then off (`.agent/component/fan.md` § "kind: controller").

    LinuxCNC enables every joint together (machine on), so ``stepper``
    and ``heater`` are accepted and not used."""

    name: str = ""
    pin: str | None = None
    max_power: float | None = None
    shutdown_speed: float | None = None
    fan_speed: float = 1.0
    idle_speed: float | None = None  # None: fan_speed
    idle_timeout: float = 30.0


@dataclass(slots=True)
class TemperatureFan:
    """Klipper's ``[temperature_fan <name>]``: a fan switched by its own
    temperature sensor (``control: watermark``) — ``max_speed`` from
    ``target_temp + max_delta`` up, ``min_speed`` from ``target_temp -
    max_delta`` down (`.agent/component/fan.md` § "kind: temperature").

    ``sensor`` is the id of the ``temperature_sensors[]`` record the
    parser makes from the section's own ``sensor_type`` / ``sensor_pin``
    / ``thermal_zone`` (the section's name: shown in the temperature plot)."""

    name: str = ""
    pin: str | None = None
    max_power: float | None = None
    shutdown_speed: float | None = None
    sensor: str = ""
    target_temp: float = 40.0
    max_delta: float = 2.0
    min_speed: float = 0.3
    max_speed: float = 1.0


@dataclass(slots=True)
class Estop:
    """The machine's single E-stop component (`.agent/component/estop.md`).

    Both fields are optional pins, like every other component — an
    empty ``[estop]`` block is valid on its own (the UI's own
    ``webgui.estop`` signal reaches ``halui.estop.activate`` through a
    plain passthrough net — ``StateService.activate_estop()`` now
    generates the pulse itself, see ``EstopWebguiMapper``), regardless
    of hardware. ``fault_pin`` is a physical E-stop loop's fault input;
    ``out_pin`` mirrors LinuxCNC's own enable state out to a physical
    pin (a lamp, a relay, ...). Independently optional — declaring
    one does not require the other.
    """

    fault_pin: str | None = None
    out_pin: str | None = None


@dataclass(slots=True)
class OutputPin:
    """``[output_pin NAME]`` (`.agent/component/io_pins.md`): a switched
    output, or PWM with ``pwm``. ``value`` is the start value and the UI
    works in ``scale`` units (Klipper's ``scale``, default 1)."""

    name: str
    pin: str
    pwm: bool = False
    value: float = 0.0
    shutdown_value: float = 0.0
    cycle_time: float = 0.1
    scale: float = 1.0


@dataclass(slots=True)
class InputPin:
    """``[input_pin NAME]``: a digital input shown in the UI; the G-code
    lines of ``rising_ngc`` / ``falling_ngc`` run on its edges."""

    name: str
    pin: str
    rising_ngc: str | None = None
    falling_ngc: str | None = None
    # ``<edge>_halpin_set: <output_pin>, <value>`` lines: (output, value).
    rising_halpin_set: list[tuple[str, float]] = field(default_factory=list)
    falling_halpin_set: list[tuple[str, float]] = field(default_factory=list)


@dataclass(slots=True)
class TemperatureSensorConfig:
    """``[temperature_sensor NAME]`` (`.agent/component/temperature_sensor.md`):
    a reading with no heater behind it, shown in the temperature plot.

    ``sensor_type`` decides what ``sensor_pin`` is:

    * ``hal`` — a HAL name: a float pin (``mycomp.temp``, it has a dot)
      or an existing signal (no dot);
    * ``temperature_host`` — no pin: the host's CPU (``rpi-monitor``,
      loaded by the generator); ``thermal_zone`` picks the zone;
    * ``temperature_mcu`` — no pin: the Remora board's own MCU;
    * anything else — a thermistor type, on the board pin ``sensor_pin``.
    """

    name: str
    sensor_type: str
    sensor_pin: str | None = None
    thermal_zone: int | None = None

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @property
    def is_hal(self) -> bool:
        return self.sensor_type.strip().lower() == "hal"

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @property
    def is_board_pin(self) -> bool:
        """A thermistor on a board pin (the only kind with an MCU pin)."""
        return self.sensor_type.strip().lower() not in ("hal", "temperature_host", "temperature_mcu")


@dataclass(slots=True)
class HomingOverride:
    """``[homing_override]`` (`.agent/component/homing_override.md`): the
    machine's homing routine. ``gcode`` runs line by line — ``G28 X``
    homes X, a bare ``G28`` homes every joint by ``HOME_SEQUENCE``,
    anything else is MDI. ``axes`` are the lower-case axis letters
    whose home button runs the routine."""

    gcode: str
    axes: str = ""


@dataclass(slots=True)
class Neopixel:
    """``[neopixel NAME]`` (`.agent/component/neopixel.md`): a WS2812 /
    SK6812 LED chain. ``segments`` are ``(first, count)`` LED groups
    (from 1, like Klipper's ``INDEX``), each one colour; default one
    segment, the whole chain. ``initial`` is RED, GREEN, BLUE, WHITE 0-1."""

    name: str
    pin: str
    chain_count: int = 1
    color_order: str = "GRB"
    segments: list[tuple[int, int]] = field(default_factory=list)
    initial: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)


@dataclass(slots=True)
class ZTilt:
    """``[z_tilt]`` (`.agent/component/z_tilt.md`): level a Z axis driven
    by several motors. ``z_positions`` are the motors' pivots (X, Y), in
    ``[stepper_z]``, ``[stepper_z1]``, ... order; ``points`` the probe
    positions. Speeds in mm/s, lengths in mm."""

    z_positions: list[tuple[float, float]]
    points: list[tuple[float, float]]
    speed: float = 50.0
    horizontal_move_z: float = 5.0
    probe_speed: float = 5.0
    retries: int = 0
    retry_tolerance: float = 0.0
    max_adjust: float = 5.0


@dataclass(slots=True)
class InputShaper:
    """Klipper's ``[input_shaper]``: per axis a shaper type and frequency
    (0 = off) for the Remora ``jointshape`` component."""

    freq_x: float = 0.0
    freq_y: float = 0.0
    type_x: str = "mzv"
    type_y: str = "mzv"
    damping_x: float = 0.1
    damping_y: float = 0.1


@dataclass(slots=True)
class Adxl345:
    """An ADXL345 on the host's SPI (resonance tests, ``TEST_RESONANCES``)."""

    spi_device: str = "/dev/spidev1.1"
    spi_speed: int = 5_000_000
    axes_map: str = "x,y,z"
    rate: int = 3200
    accel_per_hz: float = 75.0
    min_freq: float = 5.0
    max_freq: float = 133.0
    hz_per_sec: float = 1.0
    #: On a CAN node: its chip select (``sb2209:PB12``) and, when not the
    #: EBB42 / SB2209 defaults, the SPI pins.
    cs_pin: str | None = None
    sclk_pin: str | None = None
    mosi_pin: str | None = None
    miso_pin: str | None = None


@dataclass(slots=True)
class FirmwareRetraction:
    """Klipper's ``[firmware_retraction]`` (mm, mm/s): a slicer's bare
    ``G10`` / ``G11`` become these A moves (the G-code converter)."""

    retract_length: float = 0.0
    retract_speed: float = 20.0
    unretract_extra_length: float = 0.0
    unretract_speed: float = 10.0


@dataclass(slots=True)
class AdaptivePurge:
    """``[adaptive_purge]`` (KAMP's ``LINE_PURGE`` settings; mm, mm³/s): the
    purge line the G-code converter writes for a file's ``LINE_PURGE``."""

    purge_height: float = 0.8
    tip_distance: float = 0.0
    purge_margin: float = 10.0
    purge_amount: float = 30.0
    flow_rate: float = 12.0


@dataclass(slots=True)
class FilamentChange:
    """``[filament_change]`` (mm, mm/s): ``M600`` parks at ``park_x`` /
    ``park_y`` (machine coordinates; None: the X / Y minimum) ``z_lift``
    above the print, unloads, waits for Resume, loads and purges."""

    park_x: float | None = None
    park_y: float | None = None
    z_lift: float = 10.0
    unload_length: float = 50.0
    unload_speed: float = 10.0
    load_length: float = 50.0
    load_speed: float = 5.0
    purge_length: float = 20.0
    purge_speed: float = 2.0


#: Where udev puts the ACE Pro's USB serial port.
ACE_DEFAULT_SERIAL = "/dev/serial/by-id/usb-ANYCUBIC_ACE_1-if00"


#: Where an AMS node (a Remora board over a USB-serial chip) usually appears.
AMS_DEFAULT_SERIAL = "/dev/ttyUSB0"
#: Slots of an AMS: as many as the tool change hand-over has (T0 ... T3).
AMS_MAX_SLOTS = 4


@dataclass(slots=True)
class AmsSlot:
    """``[ams_slot <n>]`` — one slot of an AMS: its feed motor and its
    filament sensor, pins of the AMS node (``PB_4``, ``!`` inverts, ``^``
    pull-up, ``~`` pull-down). ``enable_pin`` defaults to ``[ams]``'s."""

    index: int
    step_pin: str = ""
    dir_pin: str = ""
    enable_pin: str | None = None
    sensor_pin: str | None = None
    rotation_distance: float = 22.0
    microsteps: int = 16
    full_steps_per_rotation: int = 200

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @property
    def steps_per_mm(self) -> float:
        return self.full_steps_per_rotation * self.microsteps / self.rotation_distance


@dataclass(slots=True)
class AmsUnit:
    """What ``[ams]`` has beyond ``[ace]``: the node's link and its motors
    (Remora AMS node firmware, ``ams/AMS_PROTOCOL.md`` in Remora-m8p)."""

    baud: int = 115200
    #: mm/s² for every feed move
    accel: float = 500.0
    slots: list[AmsSlot] = field(default_factory=list)
    #: a node input that must be on for any motor to move (the host's E-stop
    #: chain on a wire, ``GATE``); ``enable_output`` is the host pin that
    #: drives it (``iocontrol.0.user-enable-out``)
    enable_input: str | None = None
    enable_output: str | None = None
    #: the buffer between the AMS and the toolhead: an analog sensor (a node
    #: pin with an ADC, e.g. FYSETC PSF) or a digital input (on: needs filament)
    buffer_sensor: str | None = None
    buffer_input: str | None = None
    #: analog readings (0 ... 1): at rest, and at the tension end (full speed)
    buffer_neutral: float = 0.5
    buffer_tension: float = 0.9
    #: mm/s at full demand; mm fed at full demand before it counts as a jam
    #: or runout (0: no limit)
    buffer_speed: float = 10.0
    buffer_limit: float = 50.0

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @property
    def has_buffer(self) -> bool:
        return self.buffer_sensor is not None or self.buffer_input is not None


@dataclass(slots=True)
class Ace:
    """``[ace]`` — an Anycubic ACE Pro filament unit (mm, mm/s, s; positions
    in machine coordinates). The backend drives the unit; the tool change
    (``M640 P<slot>``, ``ace_change.ngc``) parks, cuts, hands over, purges.

    ``toolhead_sensor`` (required) / ``hub_sensor``: ``[input_pin]`` names —
    a filament switch before the extruder gears, one at the unit's outlet.
    ``bowden_length``: unit outlet to the toolhead sensor; the last
    ``approach_length`` of it is fed slowly until the sensor triggers.
    ``unload_length`` (default ``bowden_length`` + 50) is wound back after
    the cut. No ``cutter_*`` positions: no cut (tip forming is not done).
    ``park_x`` / ``park_y`` default to the X / Y minimum (the purge spot).
    """

    toolhead_sensor: str = ""
    hub_sensor: str | None = None
    serial: str = ACE_DEFAULT_SERIAL
    bowden_length: float = 1000.0
    feed_speed: float = 25.0
    retract_speed: float = 25.0
    approach_length: float = 100.0
    approach_speed: float = 10.0
    unload_length: float | None = None
    timeout: float = 180.0
    park_x: float | None = None
    park_y: float | None = None
    z_lift: float = 5.0
    cutter_start_x: float | None = None
    cutter_start_y: float | None = None
    cutter_end_x: float | None = None
    cutter_end_y: float | None = None
    cutter_speed: float = 50.0
    cut_retract: float = 30.0
    sensor_to_nozzle: float = 60.0
    load_speed: float = 5.0
    purge_length: float = 40.0
    purge_speed: float = 3.0
    #: ``[ams]`` in place of ``[ace]``: a Remora AMS node drives the slots, the
    #: rest (sensors, lengths, park, cut, purge) is the same
    ams: AmsUnit | None = None


@dataclass(slots=True)
class BedMesh:
    """The machine's bed mesh (`.agent/component/bed_mesh.md`).

    ``probe_count`` is the probe grid, ``(x, y)`` points — Klipper's
    ``probe_count: 3, 3``. The measured mesh itself is runtime data
    (``machine_config/bed_meshes/``), not part of the profile.
    """

    probe_count: tuple[int, int] = (3, 3)
    # Probing (BED_MESH_CALIBRATE); None: the X / Y axis limits.
    mesh_min: tuple[float, float] | None = None
    mesh_max: tuple[float, float] | None = None
    speed: float = 50.0
    horizontal_move_z: float = 5.0
    probe_speed: float = 5.0
    #: Adaptive mesh: mm around the print's area; a print's own G29 adaptive.
    adaptive_margin: float = 5.0
    adaptive: bool = False
    zero_reference_position: tuple[float, float] | None = None


@dataclass(slots=True)
class SafeZHome:
    """Klipper's ``[safe_z_home]``: X / Y go to ``home_xy_position`` (the
    nozzle) before Z homes; ``z_hop`` mm up first (at ``z_hop_speed``)."""

    home_xy_position: tuple[float, float]
    speed: float = 50.0
    z_hop: float = 0.0
    z_hop_speed: float = 15.0


@dataclass(slots=True)
class Probe:
    """The machine's single touch-probe component (`.agent/component/probe.md`).

    One field: the digital input the probe switch is wired to
    (``motion.probe-input`` on the HAL side — no ``loadrt``, it's a
    core LinuxCNC motion pin). Unlike :class:`Estop`, genuinely
    optional at the whole-section level — a machine with no touch
    probe simply never declares ``[probe]`` at all, and that is not
    an error (no UI-driven fallback needs it the way E-stop does).
    """

    pin: str | None = None
    #: The probe's position relative to the nozzle (mm), Klipper's
    #: ``[probe] x_offset`` / ``y_offset``.
    x_offset: float = 0.0
    y_offset: float = 0.0
    #: Nozzle height above the bed when the probe triggers (mm);
    #: ``None`` when the ``.cfg`` does not set it.
    z_offset: float | None = None
    #: The slow second probe move (mm/s; 0: probe once) and how far above the
    #: first trigger it starts (mm); ``None``: the backend's defaults.
    second_speed: float | None = None
    second_retract: float | None = None


@dataclass(slots=True)
class ToolLengthSensor:
    """The machine's tool-length sensor / tool setter (`.agent/component/probe.md`).

    One optional digital input. LinuxCNC has a single probe input, so
    the HAL compiler OR-s this pin with :class:`Probe`'s into
    ``motion.probe-input``; each keeps its own ``!`` (NC/NO) inversion.
    """

    pin: str | None = None


@dataclass(slots=True)
class MCU:
    """One MCU configuration (transport settings + optional identity).

    A Klipper profile may declare any number of ``[mcu]`` /
    ``[mcu NAME]`` sections; each one becomes an :class:`MCU`
    record on :attr:`MachineConfigGraph.mcus`. The fields mirror
    the source keywords:

    * ``connection`` — the transport type. The single source of
      truth for MCU behaviour: the capability class and the HAL
      router both branch on it (a derived ``is_remora`` boolean was
      removed — it couldn't scale past two transport families).
      Defaults to ``"remora-spi"`` for back-compat with the
      historical single-MCU flow.
    * ``interface`` — a free-form transport selector (e.g. a
      ``/dev/serial/by-id/...`` path for RS-485). Optional.
    * ``board`` — the operator-visible board name (e.g.
      ``"BIGTREETECH OCTOPUS"``). Optional and **never autofilled**:
      HAL generation cares about protocols and device paths, not PCB
      names — the firmware-side config generator surfaces it only
      when the profile actually declares it.
    * ``baud_rate`` / ``node_id`` / ``parity`` — the Modbus serial
      trio, only valid on ``vfd_rs485`` (or legacy ``rs485``)
      sections. ``parity`` is normalised to ``none``/``even``/
      ``odd``; all three stay ``None`` when undeclared so the
      router applies its documented defaults (9600 / 1 / none).
    * ``board_reset_pin`` — a pin on the Remora board itself, only
      valid on ``remora-spi``/``remora-eth``. Real, not invented: every
      module in the reference firmware config
      (`machine_config/example/ender3/config.txt`) is preceded by a
      `"Reset Pin"` module; this is a physical pin string like any
      other (`.agent/component/README.md` § 1 grammar), formatted at
      emission time the same way a joint's `step_pin` is.
    * ``spi_freq`` / ``spi_clk_div`` (exclusive) / ``pru_base_freq`` /
      ``spi_cs_pin`` / ``spi_cs_chip`` / ``reset_pin`` / ``reset_chip``
      — the host side of a ``remora-spi`` link, one-to-one the
      ``loadrt remora-spi`` parameters (``reset_pin`` is a host GPIO,
      not the board-side ``board_reset_pin`` above).
    * ``sync_config`` — ``False`` drops the ``remora-upload --sync``
      line (firmware without SD upload); ``None`` means on.
    * ``chip`` — derived from ``board``, never declared: ``"lpc17xx"``
      for an LPC1768 / LPC1769 board (``loadrt remora_lpc``, no SD-card
      config sync), ``None`` for everything else (STM32).
    * ``can_bitrate`` / ``can_status_bit`` — a ``remora-spi`` hub's CAN
      bus (the firmware ``"CAN"`` block); ``canbus_uuid`` / ``can_node``
      / ``can_hub`` / ``mandatory`` — a ``remora-can``
      node behind it (Remora-m8p ``CAN_PROTOCOL.md``).

    The ``hal_type`` property collapses :attr:`connection` to
    the legacy two-value discriminator the original HAL generator
    consumed (it remains the only transport ever loaded by the
    generated HALFILE).
    """

    connection: ConnectionType = "remora-spi"
    interface: str | None = None
    board: str | None = None
    baud_rate: int | None = None
    node_id: int | None = None
    parity: str | None = None
    board_reset_pin: str | None = None
    spi_freq: int | None = None
    spi_clk_div: int | None = None
    pru_base_freq: int | None = None
    #: ``step_rate`` — the step rate (steps/s per motor) the driver allows,
    #: when the firmware makes the steps on its step timer and can go above
    #: its base thread (``PRU_base_freq``). ``None``: the base thread's.
    step_rate: int | None = None
    spi_cs_pin: str | None = None
    spi_cs_chip: str | None = None
    reset_pin: str | None = None
    reset_chip: str | None = None
    sync_config: bool | None = None
    #: ``"lpc17xx"`` when ``board`` names an LPC1768 / LPC1769 board
    #: (:func:`MachineConfigParser.chip_for_board`); ``None``: STM32.
    chip: str | None = None
    can_bitrate: int | None = None
    can_status_bit: int | None = None
    canbus_uuid: str | None = None
    can_node: int | None = None
    can_hub: str | None = None
    mandatory: bool | None = None

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @property
    def hal_type(self) -> str:
        """Legacy discriminator the HAL generator consumes."""
        return connection_to_hal_type(self.connection)


@dataclass(slots=True)
class MachineConfigGraph:
    """Linked, compiler-ready representation of a machine profile.

    This is the *input* side of the compiler pipeline. It is keyed by
    section name so multi-motor axes (e.g. ``stepper_y`` and
    ``stepper_y1``) coexist without collision; the axis/joint mapping
    happens downstream in :class:`~.LinuxCNCModels.AxisBuilder`.

    Heaters live in a single dict keyed by the canonical hardware.json
    heater name (see
    :func:`backend.services.machineconfig.HeaterExtractor.derive_heater_name`).
    Extruders are stored as :class:`Extruder` instances in the same
    dict and can be retrieved by name; the ``heater`` of an extruder
    is the same object so the standard :class:`Heater` accessors work
    unchanged.
    """

    printer: Printer | None = None
    # The machine's single E-stop component. ``None`` until parsed;
    # ``hardware_json_generator.build_hardware_json`` is where "exactly
    # one [estop] is required" is actually enforced (not here — see
    # that module's docstring for why the boundary sits there and not
    # in the section-by-section parser).
    estop: Estop | None = None
    # The machine's single touch-probe component. ``None`` both before
    # parsing AND for a machine that legitimately has no probe at all
    # — unlike ``estop``, absence is never enforced as an error.
    probe: Probe | None = None
    # ``None`` when the profile declares no ``[bed_mesh]``.
    bed_mesh: BedMesh | None = None
    safe_z_home: SafeZHome | None = None
    firmware_retraction: FirmwareRetraction | None = None
    input_shaper: InputShaper | None = None
    #: Skew correction factor (x - y * factor); None without the section.
    skew_xy_factor: float | None = None
    adxl345: Adxl345 | None = None
    filament_change: FilamentChange | None = None
    adaptive_purge: AdaptivePurge | None = None
    ace: Ace | None = None
    # ``None`` without ``[homing_override]``: plain HOME_SEQUENCE homing.
    homing_override: HomingOverride | None = None
    # ``None`` without ``[z_tilt]``.
    z_tilt: ZTilt | None = None
    # Z homes on the probe (Klipper's probe:z_virtual_endstop): a probe
    # move finds the bed, then Z is homed where it stands.
    z_virtual_endstop: bool = False
    # ``[neopixel NAME]`` sections, keyed by NAME.
    neopixels: dict[str, Neopixel] = field(default_factory=dict)
    output_pins: dict[str, OutputPin] = field(default_factory=dict)
    input_pins: dict[str, InputPin] = field(default_factory=dict)
    # ``[temperature_sensor NAME]`` sections, keyed by NAME.
    temperature_sensors: dict[str, TemperatureSensorConfig] = field(default_factory=dict)
    # The tool-length sensor. ``None`` when the section is absent.
    tool_length_sensor: ToolLengthSensor | None = None
    steppers: dict[str, Stepper] = field(default_factory=dict)
    endstop_switches: dict[str, EndstopSwitch] = field(default_factory=dict)
    heaters: dict[str, Heater] = field(default_factory=dict)
    spindle_analog: SpindleAnalog | None = None
    # Multiple digital spindles keyed by canonical id
    # (``spindle_digital`` for the bare form,
    # ``spindle_digital_test`` for ``[spindle test]``, ...).
    # Single-spindle callers should prefer the ``spindle_digital``
    # deprecated property below — it returns the first declared
    # record and preserves the historical ``| None`` shape.
    spindle_digitals: dict[str, SpindleDigital] = field(default_factory=dict)
    tmc2209s: dict[str, TMC2209] = field(default_factory=dict)
    fans: dict[str, Fan] = field(default_factory=dict)
    heater_fans: dict[str, HeaterFan] = field(default_factory=dict)
    controller_fans: dict[str, ControllerFan] = field(default_factory=dict)
    temperature_fans: dict[str, TemperatureFan] = field(default_factory=dict)
    # Multiple MCUs. The key is the section's object name
    # (``"mcu"`` for the bare ``[mcu]`` form, ``"a"`` for ``[mcu a]``).
    mcus: dict[str, MCU] = field(default_factory=dict)
    # ``[duplicate_pin_override]``'s ``pins:`` list, normalised to
    # ``"<mcu_id>:<pin_id>"`` (modifiers stripped — a collision is a
    # property of the raw physical pin, not of how one caller happens
    # to invert it). An operator-declared exception to the pin-conflict
    # guard; see `.agent/component/README.md` § 3.
    duplicate_pin_overrides: frozenset[str] = field(default_factory=frozenset)

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @property
    def mcu(self) -> MCU | None:
        """Back-compat accessor returning the first declared MCU.

        Historical callers (HAL generator, hardware.json emitter)
        read ``graph.mcu`` to learn the active transport. The
        multi-MCU world uses :attr:`mcus` for the full inventory;
        this property keeps the legacy single-MCU API alive while
        the rest of the codebase migrates.
        """
        for value in self.mcus.values():
            return value
        return None

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    @property
    def spindle_digital(self) -> SpindleDigital | None:
        """Back-compat accessor returning the first declared digital spindle.

        Historical callers read ``graph.spindle_digital`` to learn the
        single spindle's HAL signal map. The multi-instance world uses
        :attr:`spindle_digitals` for the full inventory; this property
        keeps the legacy single-spindle API alive while the rest of
        the codebase migrates. Returns the first declared record (in
        dict insertion order) so a profile with one bare ``[spindle]``
        behaves identically to before.
        """
        for value in self.spindle_digitals.values():
            return value
        return None

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    def find_stepper(self, target: str) -> "Stepper | None":
        """Find a stepper by axis (``y``) or section name (``stepper_y``)."""

        axis = target.removeprefix("stepper_")
        return self.steppers.get(axis)


# A concise alias for consumers that prefer the domain term over graph shape.
MachineConfig = MachineConfigGraph


__all__ = [
    "BedMesh",
    "HomingOverride",
    "ZTilt",
    "Neopixel",
    "InputPin",
    "TemperatureSensorConfig",
    "OutputPin",
    "ConnectionType",
    "EndstopSwitch",
    "Estop",
    "Extruder",
    "Fan",
    "Heater",
    "HeaterFan",
    "ControllerFan",
    "TemperatureFan",
    "MachineConfig",
    "MachineConfigGraph",
    "MCU",
    "Printer",
    "Probe",
    "SpindleAnalog",
    "SpindleDigital",
    "Stepper",
    "TMC2209",
    "ToolLengthSensor",
    "connection_to_hal_type",
]
