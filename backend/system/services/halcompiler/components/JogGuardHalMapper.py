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

from models.machineconfig.HalFragmentModels import HalFragment
from ..netlist import get_signal, section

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
        fragment = HalFragment()
        fragment.load("oneshot", ALIVE, order=0, width=HEARTBEAT_TIMEOUT_S, retriggerable=1, rising=1, falling=1)
        fragment.load("and2", STALE, order=0)
        fragment.load("and2", MOVING, order=0)
        fragment.load("timedelay", GRACE, order=0, on_delay=STOP_GRACE_S, off_delay=0)
        fragment.load("or2", CUT, order=0)
        fragment.load("not", ENABLE, order=0)
        get_signal("jog-guard-late").write(f"{ALIVE}.out-not").read(f"{STALE}.in0")
        get_signal("jog-guard-stop").write(f"{STALE}.out").read("motion.jog-stop", f"{MOVING}.in0")
        get_signal("jog-is-active").write("motion.jog-is-active").read(f"{MOVING}.in1")
        get_signal("jog-guard-runs-on").write(f"{MOVING}.out").read(f"{GRACE}.in")
        get_signal("jog-guard-overdue").write(f"{GRACE}.out").read(f"{CUT}.in0")
        get_signal("jog-guard-off").write(f"{CUT}.out").read(f"{ENABLE}.in")
        get_signal("motion-allowed").write(f"{ENABLE}.out").read("motion.enable")
        return fragment

    # @intent:INT-0114 A realtime HAL guard stops a continuous jog without the backend or milltask
    @staticmethod
    def connect() -> None:
        """The ``webgui`` half, in ``webgui_connections.hal``."""
        section("# Jog guard: stops a jog and the machine without milltask")
        get_signal("jog-active").write("webgui.jog-active").read(f"{STALE}.in1")
        get_signal("jog-heartbeat").write("webgui.jog-heartbeat").read(f"{ALIVE}.in")
        get_signal("jog-halt").write("webgui.jog-halt").read(f"{ALIVE}.reset")
        get_signal("estop-activate").read(f"{CUT}.in1")


__all__ = ["JogGuardHalMapper"]
