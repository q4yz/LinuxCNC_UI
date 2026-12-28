"""An output that input edges set too (``<edge>_halpin_set``): one writer
per HAL signal, so it is latched — see :class:`OutputLatchHalMapper`."""
from __future__ import annotations

from models.machineconfig.HalFragmentModels import HalFragment
from models.machineconfig.HardwareJsonModels import OutputPin
from models.machineconfig.InputPinActionModels import HalpinSetAction
from ..netlist import get_signal


class OutputLatchHalMapper:
    """``<id>-latched`` = the value of the last event: a ``mux2`` chain
    fed back into its own start (a HAL signal keeps its value between
    cycles). Stage 0 is the UI (``webgui.<id>`` when ``webgui.<id>-set``
    toggles), then one stage per input edge (its ``HalpinSetAction.value``).
    A switched output is ``<id>-latched`` > 0.5."""

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def to_fragment(output_pin: OutputPin, sets: list[HalpinSetAction]) -> HalFragment:
        pin_id = output_pin.id
        latched = get_signal(f"{pin_id}-latched")
        fragment = HalFragment()
        ui_edge = fragment.load("edge", f"{pin_id}-ui-edge", order=1, both=1)
        stage = fragment.load("mux2", f"{pin_id}-set0", order=1)
        get_signal(f"{pin_id}-ui-pulse").write(f"{ui_edge}.out").read(f"{stage}.sel")
        latched.read(f"{stage}.in0")
        for k, hal_set in enumerate(sets):
            following = fragment.load("mux2", f"{pin_id}-set{k + 1}", order=1, in1=f"{hal_set.value:g}")
            get_signal(hal_set.pulse).read(f"{following}.sel")
            get_signal(f"{pin_id}-x{k}").write(f"{stage}.out").read(f"{following}.in0")
            stage = following
        latched.write(f"{stage}.out")
        if not output_pin.pwm:
            on = fragment.load("comp", f"{pin_id}-on", order=1, in0=0.5)
            latched.read(f"{on}.in1")
            get_signal(f"{pin_id}-out").write(f"{on}.out")
        return fragment


__all__ = ["OutputLatchHalMapper"]
