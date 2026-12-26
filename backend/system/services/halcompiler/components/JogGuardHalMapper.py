"""The realtime jog guard: a continuous UI jog stops without the backend
and without ``milltask``.

``webgui.jog-heartbeat`` changes with every keep-alive of the browser
(250 ms) and re-triggers a ``oneshot``. When it runs out during a jog
(``webgui.jog-active``), or ``webgui.jog-halt`` resets it::

    stale  -> motion.jog-stop              (decelerates)
    stale and still jogging after 0.5 s
           -> motion.enable low            (motion off)

The second step is needed: ``motion.jog-stop`` does nothing while the
overrides are off (M49, M51 P0; LinuxCNC masks it with the spindle override's
enable bit). ``motion.feed-inhibit`` does not stop a jog at all.

``webgui.estop`` pulls ``motion.enable`` low as well, so the on-screen E-stop
works when ``halui`` or ``milltask`` hang.

Step jogs, handwheels and other UIs never set ``jog-active``.
"""
from __future__ import annotations

from models.machineconfig.HalFragmentModels import SERVO_THREAD, Addf, HalFragment

#: As the backend's watchdog (``jog_watchdog.WATCHDOG_TIMEOUT_MS``).
HEARTBEAT_TIMEOUT_S = 0.5
#: For the deceleration of ``motion.jog-stop``.
STOP_GRACE_S = 0.5

ALIVE = "jog-guard-alive"
STALE = "jog-guard-stale"
MOVING = "jog-guard-moving"
GRACE = "jog-guard-grace"
CUT = "jog-guard-cut"
ENABLE = "jog-guard-enable"


class JogGuardHalMapper:
    # @intent:INT-0114 A realtime HAL guard stops a continuous jog without the backend or milltask
    @staticmethod
    def to_fragment() -> HalFragment:
        """The realtime half, in ``machine.hal``."""
        return HalFragment(
            loadrt=[
                f"loadrt oneshot names={ALIVE}",
                f"loadrt and2 names={STALE},{MOVING}",
                f"loadrt timedelay names={GRACE}",
                f"loadrt or2 names={CUT}",
                f"loadrt not names={ENABLE}",
            ],
            addf=[Addf(name, SERVO_THREAD, order=0) for name in (ALIVE, STALE, MOVING, GRACE, CUT, ENABLE)],
            setp=[
                f"setp {ALIVE}.width {HEARTBEAT_TIMEOUT_S}",
                f"setp {ALIVE}.retriggerable 1",
                f"setp {ALIVE}.rising 1",
                f"setp {ALIVE}.falling 1",
                f"setp {GRACE}.on-delay {STOP_GRACE_S}",
                f"setp {GRACE}.off-delay 0",
            ],
            nets=[
                f"net jog-guard-late {ALIVE}.out-not => {STALE}.in0",
                f"net jog-guard-stop {STALE}.out => motion.jog-stop {MOVING}.in0",
                f"net jog-is-active motion.jog-is-active => {MOVING}.in1",
                f"net jog-guard-runs-on {MOVING}.out => {GRACE}.in",
                f"net jog-guard-overdue {GRACE}.out => {CUT}.in0",
                f"net jog-guard-off {CUT}.out => {ENABLE}.in",
                f"net motion-allowed {ENABLE}.out => motion.enable",
            ],
        )

    # @intent:INT-0114 A realtime HAL guard stops a continuous jog without the backend or milltask
    @staticmethod
    def to_lines() -> list[str]:
        """The ``webgui`` half, in ``webgui_connections.hal``."""
        return [
            "# Jog guard: stops a jog and the machine without milltask",
            f"net jog-active webgui.jog-active => {STALE}.in1",
            f"net jog-heartbeat webgui.jog-heartbeat => {ALIVE}.in",
            f"net jog-halt webgui.jog-halt => {ALIVE}.reset",
            f"net estop-activate => {CUT}.in1",
            "",
        ]


__all__ = ["JogGuardHalMapper"]
