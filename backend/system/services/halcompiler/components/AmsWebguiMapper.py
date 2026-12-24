"""``[ams]`` -> `webgui_connections.hal`: UI manual command port, abort button,
connected status, slot sensors and motor modes for the AMS card.

Program moves go directly from NGC (``motion.*``) to ``io-<board>.cmd.*`` in
``machine.hal`` — no backend handshake. Manual moves (including while paused)
go from ``webgui.ams-manual-*`` to ``io-<board>.manual.*``.
"""
from __future__ import annotations

from core import filament_contract as c
from mappers.machineconfig import PinStringMapper
from models.machineconfig.HardwareJsonModels import Ams

from ..mcus.IoBoardRouterMapper import IoBoardRouterMapper


class AmsWebguiMapper:
    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def to_lines(ams: Ams, *, program_running_defined: bool = False) -> list[str]:
        boards: list[str] = []
        for slot in ams.slots:
            mcu_id = PinStringMapper.from_string(slot.step_pin).mcu_id
            if mcu_id and mcu_id not in boards:
                boards.append(mcu_id)
        if not boards:
            return []

        lines = ["# AMS UI manual port, status, link-loss pause, and abort"]
        primary = IoBoardRouterMapper.component_name(boards[0])
        has_feed = ams.buffer is not None or ams.feed_source is not None
        running_net = (
            f"net ve-program-running => {primary}-disc-pause.in1"
            if program_running_defined
            else f"net ve-program-running halui.program.is-running => {primary}-disc-pause.in1"
        )
        lines.extend([
            f"net {primary}-connected => webgui.ams-connected",
            running_net,
        ])
        if has_feed:
            lines.extend([
                "net ve-program-running => ams-feed.program-running",
                "net ams-pause ams-pause-or.out => halui.program.pause",
            ])
        else:
            lines.append(f"net {primary}-disc-pause {primary}-disc-pause.out => halui.program.pause")
        lines.extend([
            f"net ams-manual-start webgui.{c.PIN_MANUAL_START} => {primary}.manual.start",
            f"net ams-manual-motor webgui.{c.PIN_MANUAL_MOTOR} => {primary}.manual.motor",
            f"net ams-manual-distance webgui.{c.PIN_MANUAL_DISTANCE} => {primary}.manual.distance",
            f"net ams-manual-speed webgui.{c.PIN_MANUAL_SPEED} => {primary}.manual.speed",
            f"net ams-manual-stop webgui.{c.PIN_MANUAL_STOP} => {primary}.manual.stop-mode",
            f"net ams-manual-done {primary}.manual.done => webgui.{c.PIN_MANUAL_DONE}",
            f"net ams-manual-error {primary}.manual.error => webgui.{c.PIN_MANUAL_ERROR}",
            f"net ams-manual-on-sensor {primary}.manual.on-sensor => webgui.{c.PIN_MANUAL_ON_SENSOR}",
            f"net ams-manual-moved {primary}.manual.moved => webgui.{c.PIN_MANUAL_MOVED}",
            f"net ams-manual-error-code {primary}.manual.error-code => webgui.{c.PIN_MANUAL_ERROR_CODE}",
            f"net webgui-io-abort webgui.{c.PIN_ABORT} => io-abort-or.in1",
        ])
        for slot in ams.slots:
            board = PinStringMapper.from_string(slot.step_pin).mcu_id
            if board:
                lines.append(
                    f"net ams-slot-{slot.index}-mode {IoBoardRouterMapper.component_name(board)}.ams-slot-{slot.index}.mode"
                    f" => webgui.ams-slot-{slot.index}-mode"
                )
            if slot.sensor_pin:
                lines.append(f"net ams-slot-{slot.index}-sensor => webgui.ams-slot-{slot.index}-sensor")
        lines.append("")
        return lines


__all__ = ["AmsWebguiMapper"]
