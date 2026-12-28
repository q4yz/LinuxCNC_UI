"""What one component or MCU router contributes to `machine.hal`.

Mappers never emit text. They return a :class:`HalFragment`, because
HAL is a netlist, not a document — `addf` order is functionally
meaningful (which thread runs a function first), and a signal a
component exports as a :class:`PinRequest` isn't real HAL until an MCU
router (a second, separate mapper) binds it to a physical pin. Text
assembly and ordering are the assembler's job
(`.agent/component/README.md` § 4), never a mapper's.
"""

from __future__ import annotations

from typing import Any
from dataclasses import dataclass, field
from enum import Enum

from .PinModels import ParsedPin

#: The two realtime threads a `.hal` file schedules functions into.
BASE_THREAD = "base-thread"
SERVO_THREAD = "servo-thread"


class PinRole(Enum):
    """What a requested pin is *for* — routers dispatch on this.

    A parport router treats STEP differently from DIR (only STEP gets
    `-out-reset`); a fieldbus router may not distinguish them at all.
    More roles land as later phases add components.
    """

    STEP = "step"
    DIR = "dir"
    ENABLE = "enable"
    ENDSTOP = "endstop"
    #: A command going out to a peripheral (spindle run/reverse/speed).
    #: Direction, not device — any I/O-only MCU can carry one.
    SPINDLE_OUT = "spindle_out"
    #: Feedback coming in from a peripheral (spindle speed/at-speed/health).
    SPINDLE_IN = "spindle_in"
    #: A duty/setpoint value going out to hardware (heater PID output,
    #: a referenced fan's commanded speed) — `remora.SP.N` on class B.
    ANALOG_OUT = "analog_out"
    #: One colour segment of a WS2812 / SK6812 chain (``PinRequest.led``):
    #: a set point carrying 0xRRGGBB, the chain a firmware "RGB" module.
    RGB = "rgb"
    #: A measured value coming in from hardware (a thermistor reading)
    #: — `remora.PV.N` on class B.
    ANALOG_IN = "analog_in"
    #: A CAN node's ADXL345 (``PinRequest.accel``): its chip select; the
    #: X / Y accelerations on two ``remora.PV.N`` (``<signal>-x`` / ``-y``).
    ACCEL = "accel"
    #: A generic digital output — direction, not device (same "any
    #: I/O-capable MCU can carry one" contract as SPINDLE_OUT). Used
    #: by the E-stop component's `out_pin` (`estop.md` § 3).
    DIGITAL_OUT = "digital_out"
    #: A generic digital input. Mechanically identical to ENDSTOP on
    #: every router today (a plain level read); kept as its own role
    #: rather than reusing ENDSTOP so a router's firmware-module
    #: naming (and a future validator rule) can tell "this is a home
    #: switch" from "this is some other digital input" apart. Used by
    #: the E-stop component's `fault_pin`.
    DIGITAL_IN = "digital_in"


@dataclass(frozen=True, slots=True)
class Addf:
    """One `addf <func> <thread>` line.

    ``order`` is the tie-break within one thread, per the role tiers
    README § 4 documents (base: read=0, make-pulses=1, write=2,
    reset=3; servo: read=0, motion=1, processing motion's output=2,
    write=3) — never a raw line
    index, since two mappers contributing to the same thread don't
    know about each other's position.
    """

    func: str
    thread: str
    order: float = 0


@dataclass(frozen=True, slots=True)
class PinRequest:
    """"I need `signal` wired to a physical pin" — resolved in pass 2.

    ``owner`` is the requesting entity's id, kept only for diagnostics
    (a router that can't satisfy a request names who asked).

    ``sensor_type`` is optional, role-specific metadata: only
    ``ANALOG_IN``'s Remora routing reads it today, to look up the
    thermistor curve (`beta`/`r0`/`t0`) a `config.txt` "Temperature"
    module needs — the router has no other way to see a sensor's
    ``temperature_sensors[].type`` field, since it only ever receives
    the flat request list, not the source records.

    """

    signal: str
    role: PinRole
    pin: ParsedPin
    owner: str
    sensor_type: str | None = None
    #: ``PinRole.RGB`` only: ``(chain_count, color_order, first, count)``.
    led: tuple[int, str, int, int] | None = None
    #: ``PinRole.ACCEL`` only: ``(axes_map, rate, sck, mosi, miso)``, the
    #: SPI pins bare (``PB10``) or ``None`` for the node's defaults.
    accel: tuple[str, int, str | None, str | None, str | None] | None = None
    #: The touch probe on the same Remora board as Z's step generator: Z's
    #: joint number — the router adds a "Probe Latch" module (the exact step
    #: count at the trigger edge, on ``probe-latch``).
    latch_joint: int | None = None
    #: ``PinRole.STEP`` on an ``io_board`` MCU:
    #: ``(motor_id, steps_per_mm, accel_mm_s2, stop_signal)``.
    motor: tuple[int, float, float, str | None] | None = None
    #: ``PinRole.ANALOG_IN`` for ``[analog_input]``: ``(scale, offset, update_hz)``.
    analog_in: tuple[float, float, int] | None = None


@dataclass(frozen=True, slots=True)
class FirmwareModuleRequest:
    """"This physical pin needs a firmware module entry" — a Remora-style
    board has no HAL pin to route at all; the pin only exists inside a
    `config.txt` sidecar the router assembles once per MCU. Kept
    parallel to :class:`PinRequest` rather than folded into it because
    it never becomes a `net` — routing it through the pin-router path
    would force every router to special-case "requests with nowhere to
    net".
    """

    mcu_id: str
    module: dict[str, object]


@dataclass(frozen=True, slots=True)
class RouterMcu:
    """One MCU as its router's ``base_fragment`` sees it: the record plus
    what the assembler knows from the rest of the machine (a bare MCU
    record has no notion of which spindle rides it or which E-stop input
    it reads)."""

    mcu: Any  # HardwareJsonModels.McuInfo (kept untyped: no import cycle)
    #: A CAN hub: the input bit that is 1 while every mandatory node runs.
    can_status_bit: int | None = None
    #: The ``[estop] fault_pin`` is read through this MCU.
    estop_fault: bool = False
    #: A heater's output is on this MCU: its ``heater`` components'
    #: ``heater-fault`` gates LinuxCNC's enable (min / max temperature,
    #: thermal runaway -> E-stop).
    heater_fault: bool = False
    #: The spindle routed to this MCU (a VFD): its RPM range.
    spindle_min_rpm: float | None = None
    spindle_max_rpm: float | None = None


@dataclass
class HalFragment:
    """One component's (or one MCU router's) contribution.

    Every field is a flat list the assembler concatenates — ``addf``
    additionally gets globally sorted by ``(thread, order)`` since
    thread order is a cross-component invariant, not a per-fragment one.
    """

    #: Commands that must finish before any realtime component loads —
    #: rendered first (e.g. ``loadusr -w remora-upload --sync``, which
    #: needs the SPI link before ``loadrt remora-spi`` takes it).
    preload: list[str] = field(default_factory=list)
    loadrt: list[str] = field(default_factory=list)
    loadusr: list[str] = field(default_factory=list)
    addf: list[Addf] = field(default_factory=list)
    setp: list[str] = field(default_factory=list)
    #: Only the finished file has these: mappers connect signals of the
    #: compile's netlist (``services.halcompiler.netlist``) instead.
    nets: list[str] = field(default_factory=list)
    requests: list[PinRequest] = field(default_factory=list)
    firmware_modules: list[FirmwareModuleRequest] = field(default_factory=list)
    #: Sidecar files a router emits alongside HAL (Remora `config.txt`,
    #: EtherCAT slave XML, `vfd.ini`) — keyed by relative filename.
    files: dict[str, str] = field(default_factory=dict)

    # @intent:INT-0115 Mappers connect signals of a per-compile netlist; only listed signals take several writers
    def load(self, module: str, name: str, order: float | None = None, **pins: float | str) -> str:
        """Load one realtime component: ``loadrt <module> names=<name>``, its
        function in the servo thread at ``order`` (``None``: the caller adds
        the functions) and ``setp`` for ``pins`` (``on_delay=0``)."""
        self.loadrt.append(f"loadrt {module} names={name}")
        if order is not None:
            self.addf.append(Addf(name, SERVO_THREAD, order))
        self.set(name, **pins)
        return name

    # @intent:INT-0115 Mappers connect signals of a per-compile netlist; only listed signals take several writers
    def set(self, component: str, **pins: float | str) -> None:
        """``setp <component>.<pin> <value>`` for every pin (``_`` = ``-``)."""
        self.setp += [f"setp {component}.{pin.replace('_', '-')} {value}" for pin, value in pins.items()]

    # @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
    def extend(self, other: "HalFragment") -> None:
        """Append every field of ``other`` onto ``self``, in place."""
        self.preload.extend(other.preload)
        self.loadrt.extend(other.loadrt)
        self.loadusr.extend(other.loadusr)
        self.addf.extend(other.addf)
        self.setp.extend(other.setp)
        self.nets.extend(other.nets)
        self.requests.extend(other.requests)
        self.firmware_modules.extend(other.firmware_modules)
        self.files.update(other.files)


# @intent:INT-0043 Machine configuration is typed models; hardware.json stays a dict validated per record
def combine(fragments: list[HalFragment]) -> HalFragment:
    """Concatenate ``fragments`` in order into one."""
    result = HalFragment()
    for fragment in fragments:
        result.extend(fragment)
    return result
