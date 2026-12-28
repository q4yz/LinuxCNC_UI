"""One digital spindle -> :class:`HalFragment` (`.agent/component/digital_spindle.md` § 3).

Transport-independent: this mapper never mentions RS-485, Modbus or
EtherCAT. It emits the hardware-agnostic half of the spindle wiring
(scale stages, at-speed derivation, health exports) plus a
:class:`PinRequest` per declared pin; whichever MCU router owns the
pin's `<mcu_id>:` prefix supplies the other half. That split is what
lets one spindle template serve every transport (README § 2 — a
`vfd_rs485` MCU is capability class C, "carries a spindle, never a
joint").

Runs once per `tools[]` entry of `type == "spindle_digital"`,
independent of the machine's motion capability class — a spindle has
its own MCU and is never dispatched through
:class:`.StepperHalMapper`/:class:`.RemoraStepperHalMapper`.
"""

from __future__ import annotations


from mappers.machineconfig import PinStringMapper
from models.machineconfig.HardwareJsonModels import Tool
from models.machineconfig.HalFragmentModels import HalFragment, PinRequest, PinRole
from ..netlist import get_signal

#: `near` component tuning — spec's documented defaults (digital_spindle.md § 3).
_NEAR_SCALE = 1.02
#: Tolerance band fraction of `min_rpm` used when no `at_speed_pin` exists
#: and at-speed must be derived from `speed_fb_pin` instead.
_NEAR_DIFFERENCE_FRACTION = 0.05

#: (hardware.json field, health-signal suffix) — routed identically,
#: each independently optional (`.agent/component/digital_spindle.md` § 4).
_HEALTH_PINS: tuple[tuple[str, str], ...] = (
    ("fault_pin", "fault"),
    ("is_connected_pin", "is-connected"),
    ("error_count_pin", "error-count"),
)


class _SpindleContext:
    """Encapsulates state for a single spindle mapping pass to eliminate parameter bloat."""

    def __init__(self, spindle: Tool) -> None:
        self.spindle = spindle
        self.fragment = HalFragment()
        self.spindle_id = spindle.id
        self.n = spindle.spindle_number or 0

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    def request(self, field: str, signal: str, role: PinRole) -> None:
        """Helper to conditionally append a PinRequest if the field exists."""
        raw: str | None = getattr(self.spindle, field)
        if raw:
            self.fragment.requests.append(
                PinRequest(
                    signal=signal,
                    role=role,
                    pin=PinStringMapper.from_string(raw),
                    owner=self.spindle_id
                )
            )

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    def build_speed_command(self) -> None:
        """Generates speed scaling logic and routes the winning speed to the drive.

        Every digital spindle gets a `mux2` selector between LinuxCNC's
        own G-code-commanded speed and the WebGUI's absolute manual
        override (`absolute_master_override`/`_enable` —
        `SpindleDigitalService._forward`'s "master override" path) —
        never a direct `spindle.N.speed-out => <drive>` connection.
        A HAL pin can only ever belong to one signal: if the drive's
        speed-command pin were hardwired straight onto the G-code
        signal here, `webgui_connections.hal`'s override wiring would
        have to fight it for the same physical pin — a "pin already
        linked" load failure, not a soft conflict. `SpindleWebguiMapper`
        only ever ADDS the `webgui.*` pins onto the `mux2.in1`/`mux2.sel`
        signals this method declares; the selection logic itself lives
        here, once, centralized — see `.agent/component/digital_spindle.md`.
        """
        rpm_scale = self.spindle.rpm_scale
        scaled = rpm_scale is not None and rpm_scale != 1.0

        speed_cmd = get_signal("spindle-speed-cmd").write(f"spindle.{self.n}.speed-out")
        if scaled:
            scale = self.fragment.load("scale", f"scale-{self.spindle_id}-cmd", order=2, gain=str(rpm_scale))
            speed_cmd.read(f"{scale}.in")
            speed_cmd = get_signal(f"{self.spindle_id}-speed-out").write(f"{scale}.out")

        # mux2: in0 = G-code-commanded speed (already reflects the
        # operator's *relative* spindle-speed override too — that one
        # is native LinuxCNC behaviour via halui.spindle.N.override.*,
        # wired by SpindleWebguiMapper, no mux2 needed for it). in1 /
        # sel are declared here as bare signals with no writer yet —
        # SpindleWebguiMapper adds the actual webgui.absolute-master-
        # override(-enable) pins onto them from webgui_connections.hal,
        # same "component declares the signal, webgui mapper adds the
        # UI pin later" pattern every other status/control signal in
        # this file already uses.
        mux_name = self.fragment.load("mux2", f"mux2-{self.spindle_id}", order=2)
        speed_cmd.read(f"{mux_name}.in0")
        get_signal(f"{self.spindle_id}-web-target-rpm").read(f"{mux_name}.in1")
        get_signal(f"{self.spindle_id}-use-web-rpm").read(f"{mux_name}.sel")

        target_signal = f"{self.spindle_id}-target-rpm"
        get_signal(target_signal).write(f"{mux_name}.out")
        self.request("speed_pin", target_signal, PinRole.SPINDLE_OUT)

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    def build_run_reverse(self) -> None:
        get_signal("spindle-forward").write(f"spindle.{self.n}.forward")
        self.request("run_pin", "spindle-forward", PinRole.SPINDLE_OUT)

        if self.spindle.reverse_pin:
            get_signal("spindle-reverse").write(f"spindle.{self.n}.reverse")
            self.request("reverse_pin", "spindle-reverse", PinRole.SPINDLE_OUT)

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    def build_feedback_and_at_speed(self) -> None:
        has_speed_fb = bool(self.spindle.speed_fb_pin)
        has_at_speed = bool(self.spindle.at_speed_pin)

        if has_speed_fb:
            rpm_scale = self.spindle.rpm_scale
            gain = (1.0 / rpm_scale) if rpm_scale not in (None, 0) else 1.0
            fb_raw_signal = f"{self.spindle_id}-speed-fb-raw"

            scale = self.fragment.load("scale", f"scale-{self.spindle_id}-fb", order=0, gain=gain)
            get_signal(fb_raw_signal).read(f"{scale}.in")
            get_signal("spindle-speed-fb").write(f"{scale}.out").read(f"spindle.{self.n}.speed-in")

            self.request("speed_fb_pin", fb_raw_signal, PinRole.SPINDLE_IN)

        if has_at_speed:
            get_signal("spindle-at-speed").read(f"spindle.{self.n}.at-speed")
            self.request("at_speed_pin", "spindle-at-speed", PinRole.SPINDLE_IN)
        elif has_speed_fb:
            min_rpm = self.spindle.min_rpm or 0
            near = self.fragment.load(
                "near", f"near-{self.spindle_id}-at-speed", order=0,
                scale=_NEAR_SCALE, difference=min_rpm * _NEAR_DIFFERENCE_FRACTION,
            )
            # Compares against the *winning* commanded speed
            # (mux2's output — see build_speed_command), not the raw
            # G-code signal: while the WebGUI's absolute override is
            # active, the drive is being commanded to that RPM, not
            # the G-code's, and at-speed must track what's actually
            # being asked of it.
            get_signal(f"{self.spindle_id}-target-rpm").read(f"{near}.in1")
            get_signal("spindle-speed-fb").read(f"{near}.in2")
            get_signal("spindle-at-speed").write(f"{near}.out").read(f"spindle.{self.n}.at-speed")
        else:
            self.fragment.set(f"spindle.{self.n}", at_speed="true")

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    def build_health(self) -> None:
        for field, suffix in _HEALTH_PINS:
            if getattr(self.spindle, field):
                self.request(field, f"{self.spindle_id}-{suffix}", PinRole.SPINDLE_IN)


class DigitalSpindleHalMapper:
    """Speed command, run/reverse, feedback/at-speed, health — one spindle."""

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def to_fragment(spindle: Tool) -> HalFragment:
        ctx = _SpindleContext(spindle)

        ctx.build_speed_command()
        ctx.build_run_reverse()
        ctx.build_feedback_and_at_speed()
        ctx.build_health()

        return ctx.fragment


__all__ = ["DigitalSpindleHalMapper"]