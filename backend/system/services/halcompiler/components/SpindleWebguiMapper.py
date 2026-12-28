"""One digital spindle's status/control signals -> `webgui_connections.hal`."""

from __future__ import annotations

from models.machineconfig.HardwareJsonModels import Tool
from ..netlist import get_signal, section

#: (hardware.json field, machine.hal signal, webgui pin) — only
#: emitted when the machine.hal side actually created that signal
#: (mirrors `DigitalSpindleHalMapper`'s own presence checks).
_READOUTS: tuple[tuple[str, str, str], ...] = (
    ("run_pin", "spindle-forward", "spindle-forward"),
    ("reverse_pin", "spindle-reverse", "spindle-reverse"),
    ("is_connected_pin", "{id}-is-connected", "is-connected"),
    ("error_count_pin", "{id}-error-count", "error-count"),
    # The runtime's "last error" is this compiler's "fault" — same
    # health concept, different name on each side of the pin.
    ("fault_pin", "{id}-fault", "last-error"),
)


class SpindleWebguiMapper:
    """`net` lines binding one spindle's status onto its `webgui.*` pins."""

    # @intent:INT-0329 One digital spindle's status/control signals -> webgui_connections.hal
    @staticmethod
    def connect(spindle: Tool) -> None:
        spindle_id = spindle.id
        n = spindle.spindle_number or 0
        suffix = spindle_id.replace("spindle_digital", "", 1)

        section(
            "# ----------------------------------------------------------",
            f"# Spindle: {spindle_id}",
            "# ----------------------------------------------------------",
        )

        # Commanded speed — the WINNING speed (mux2's output, always
        # emitted by DigitalSpindleHalMapper), not the raw G-code
        # signal: while the absolute override is active this is what
        # the drive is actually being asked for, and the display
        # should track that, not a value the drive is ignoring.
        get_signal(f"{spindle_id}-target-rpm").read(f"webgui.TargetRpm{suffix}")

        if spindle.speed_fb_pin:
            get_signal("spindle-speed-fb").read(f"webgui.rpm-out{suffix}")

        if spindle.at_speed_pin or spindle.speed_fb_pin:
            # Either wired straight from the drive's own bit, or
            # derived by the `near` component — both name the signal
            # `spindle-at-speed` (see `DigitalSpindleHalMapper`).
            get_signal("spindle-at-speed").read(f"webgui.spindle-at-speed{suffix}")

        for field, signal_template, pin in _READOUTS:
            if getattr(spindle, field):
                get_signal(signal_template.format(id=spindle_id)).read(f"webgui.{pin}{suffix}")

        # --- Web GUI Override (Percentage) ---
        # Native LinuxCNC behaviour: `halui.spindle.N.override.*`
        # scales the G-code-commanded speed itself, so this already
        # reaches the drive through `spindle.N.speed-out` with no
        # mux2 involved — that selector only arbitrates the *absolute*
        # override below, which bypasses the G-code speed entirely.
        section(
            "# --- Web GUI Override (Percentage) ---",
            "# 1. Enable direct value mode",
            f"setp halui.spindle.{n}.override.direct-value true",
            "# 2. Set the scale so each count equals 1% (0.01)",
            f"setp halui.spindle.{n}.override.scale 0.01",
            "# 3. Connect the web signal to the counts pin",
        )
        get_signal(f"spindle-override-{spindle_id}").write(f"webgui.override{suffix}").read(f"halui.spindle.{n}.override.counts")

        # --- Web GUI Override (Absolute) ---
        # `<id>-web-target-rpm`/`<id>-use-web-rpm` are declared as
        # bare signals in machine.hal (mux2.in1/mux2.sel are already
        # readers) — these two lines are the only place their actual
        # writer pins get added, same "component declares, webgui
        # mapper connects the UI" split as every other signal here.
        section("# --- Web GUI Override (Absolute) ---")
        absolute = "webgui.absolute-master-override"
        get_signal(f"{spindle_id}-web-target-rpm").write(f"{absolute}{suffix}").read(f"mux2-{spindle_id}.in1")
        get_signal(f"{spindle_id}-use-web-rpm").write(f"{absolute}-enable{suffix}").read(f"mux2-{spindle_id}.sel")


__all__ = ["SpindleWebguiMapper"]
