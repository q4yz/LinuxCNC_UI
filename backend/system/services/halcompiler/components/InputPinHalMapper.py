"""``[output_pin NAME]`` / ``[input_pin NAME]`` -> machine.hal
(`.agent/component/io_pins.md`; the webgui / halui half is
`InputPinWebguiMapper`)."""
from __future__ import annotations

from mappers.machineconfig import PinStringMapper
from models.machineconfig.HalFragmentModels import HalFragment, PinRequest, PinRole
from models.machineconfig.HardwareJsonModels import HalpinSet as HardwareHalpinSet, InputPin
from models.machineconfig.InputPinActionModels import HalpinSetAction, MdiCommand
from ..netlist import get_signal


class InputPinHalMapper:
    # @intent:INT-0313 [output_pin NAME] / [input_pin NAME] -> machine.hal
    @staticmethod
    def halpin_set(pin: InputPin, edge: str) -> list[HardwareHalpinSet]:
        return pin.rising_halpin_set if edge == "rising" else pin.falling_halpin_set

    # @intent:INT-0313 [output_pin NAME] / [input_pin NAME] -> machine.hal
    @staticmethod
    def halpin_sets(input_pins: list[InputPin]) -> list[HalpinSetAction]:
        """Every ``*_halpin_set`` entry, in declaration order (= latch order)."""
        return [
            HalpinSetAction(pin.id, edge, entry.output, entry.value)
            for pin in input_pins
            for edge in ("rising", "falling")
            for entry in InputPinHalMapper.halpin_set(pin, edge)
        ]

    # @intent:INT-0313 [output_pin NAME] / [input_pin NAME] -> machine.hal
    @staticmethod
    def latched_output_ids(input_pins: list[InputPin]) -> set[str]:
        return {s.output_id for s in InputPinHalMapper.halpin_sets(input_pins)}

    # @intent:INT-0313 [output_pin NAME] / [input_pin NAME] -> machine.hal
    @staticmethod
    def mdi_commands(input_pins: list[InputPin]) -> list[MdiCommand]:
        """Every input edge with G-code, in declaration order — the INI's
        ``MDI_COMMAND`` order is the ``halui.mdi-command-NN`` numbering, so
        the INI renderer and `InputPinWebguiMapper` both read this one list."""
        commands: list[MdiCommand] = []
        for pin in input_pins:
            for edge in ("rising", "falling"):
                gcode = pin.rising_ngc if edge == "rising" else pin.falling_ngc
                if gcode:
                    commands.append(MdiCommand(len(commands), pin.id, edge, f"{pin.id}_{edge}".lower(), gcode))
        return commands

    # @intent:INT-0313 [output_pin NAME] / [input_pin NAME] -> machine.hal
    @staticmethod
    def to_fragment(input_pin: InputPin) -> HalFragment:
        pin_id = input_pin.id
        fragment = HalFragment(
            requests=[
                PinRequest(
                    signal=f"{pin_id}-in",
                    role=PinRole.DIGITAL_IN,
                    pin=PinStringMapper.from_string(input_pin.pin),
                    owner=pin_id,
                )
            ]
        )
        if input_pin.falling_ngc:
            fragment.load("not", f"{pin_id}-released", order=1)
            get_signal(f"{pin_id}-in").read(f"{pin_id}-released.in")
        # One pulse per edge that sets an output (``HalpinSetAction.pulse``).
        for edge in ("rising", "falling"):
            if not InputPinHalMapper.halpin_set(input_pin, edge):
                continue
            detector = fragment.load("edge", f"{pin_id}-{edge}-edge", order=1)
            if edge == "falling":
                fragment.set(detector, in_edge=0)
            get_signal(f"{pin_id}-in").read(f"{detector}.in")
            get_signal(f"{pin_id}-{edge}").write(f"{detector}.out")
        return fragment


__all__ = ["InputPinHalMapper"]
