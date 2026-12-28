"""Pause & Inspect (Z-axis lift + spindle inhibit) -> `webgui_connections.hal`."""

from __future__ import annotations

from models.machineconfig.HalFragmentModels import HalFragment
from ..netlist import get_signal, section

#: 0.001 mm per external offset count (``axis.z.eoffset-scale``).
COUNTS_PER_MM = 1000
#: the lift + the live Z offset, in counts
BABYSTEP_SUM = "z-babystep-sum"
LIFT_CONV = "inspect-z-lift-conv"
EOFFSET_COUNTS = "z-eoffset-counts"


class PauseInspectWebguiMapper:
    """`net`/`setp` lines wiring the Pause & Inspect safety feature."""

    #: `spindle.N.inhibit` is per-spindle (real `halcmd show` output
    #: confirmed there is no global `motion.spindle-inhibit`) — see
    #: INT-0324 for the single-spindle-only caveat.
    _SPINDLE_INDEX = 0

    # @intent:INT-0324 Pause & Inspect
    @staticmethod
    def to_fragment() -> HalFragment:
        """The realtime half, in ``machine.hal`` (``HalAssembler``, on the
        same gate as :meth:`connect`). A realtime component can be
        ``loadrt``-ed only once per session — a second ``loadrt sum2``
        fails "already exists" and its instances never appear; in
        ``machine.hal`` the renderer merges these with the other mappers'
        (CoreXY's ``sum2``, a heater fan's ``conv_bit_float``) into one line.
        The lift and the live Z offset (webgui.z-offset, mm) share Z's
        external offset: summed in counts of 0.001 mm (a bit -> float
        lift of 1 mm, the offset × 1000). The bed mesh is not in it: it
        is realtime, in the Z joints (BedMeshHalMapper)."""
        fragment = HalFragment()
        fragment.load("conv_bit_float", LIFT_CONV, order=2)
        fragment.load("sum2", BABYSTEP_SUM, order=2, gain0=COUNTS_PER_MM, gain1=COUNTS_PER_MM)
        fragment.load("conv_float_s32", EOFFSET_COUNTS, order=2)
        fragment.set("axis.z", eoffset_enable=1, eoffset_scale=1 / COUNTS_PER_MM)
        get_signal("inspect-z-lift-mm").write(f"{LIFT_CONV}.out").read(f"{BABYSTEP_SUM}.in0")
        get_signal("z-eoffset-total").write(f"{BABYSTEP_SUM}.out").read(f"{EOFFSET_COUNTS}.in")
        get_signal("z-eoffset-counts").write(f"{EOFFSET_COUNTS}.out").read("axis.z.eoffset-counts")
        return fragment

    # @intent:INT-0324 Pause & Inspect
    @staticmethod
    def connect() -> None:
        """The ``webgui`` / ``halui`` half, in ``webgui_connections.hal``:
        nets only — never ``loadrt`` / ``addf`` (see :meth:`to_fragment`)."""
        section("# Pause & Inspect (external offsets & spindle inhibit) + the live Z offset")
        get_signal("inspect-spindle-inhibit").write("webgui.inspect-spindle-inhibit").read(
            f"spindle.{PauseInspectWebguiMapper._SPINDLE_INDEX}.inhibit")
        # TRUE only while E-stop actually is active — see module
        # docstring for why iocontrol.0.user-enable-out (estop-out)
        # is the wrong polarity for this.
        get_signal("estop-is-active").write("halui.estop.is-activated").read("axis.z.eoffset-clear")
        get_signal("inspect-z-lift-bit").write("webgui.inspect-z-lift").read(f"{LIFT_CONV}.in")
        get_signal("z-offset-mm").write("webgui.z-offset").read(f"{BABYSTEP_SUM}.in1")


__all__ = ["PauseInspectWebguiMapper"]
