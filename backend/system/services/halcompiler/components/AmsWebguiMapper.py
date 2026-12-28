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
from ..netlist import get_signal, section
from ..signals import AMS_PAUSE, IO_ABORT


class AmsWebguiMapper:
    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def connect(ams: Ams) -> None:
        boards: list[str] = []
        for slot in ams.slots:
            mcu_id = PinStringMapper.from_string(slot.step_pin).mcu_id
            if mcu_id and mcu_id not in boards:
                boards.append(mcu_id)
        if not boards:
            return

        section("# AMS UI manual port, status, link-loss pause, and abort")
        primary = IoBoardRouterMapper.component_name(boards[0])
        get_signal(f"{primary}-connected").read("webgui.ams-connected")
        running = get_signal("ve-program-running").write("halui.program.is-running").read(f"{primary}-disc-pause.in1")
        if ams.buffer is not None or ams.feed_source is not None:
            running.read("ams-feed.program-running")
            pause = AMS_PAUSE.write(f"{AMS_PAUSE.gate}.out")
        else:
            pause = get_signal(f"{primary}-disc-pause").write(f"{primary}-disc-pause.out")
        pause.read("halui.program.pause")
        for name, ui_pin in (
            ("start", c.PIN_MANUAL_START),
            ("motor", c.PIN_MANUAL_MOTOR),
            ("distance", c.PIN_MANUAL_DISTANCE),
            ("speed", c.PIN_MANUAL_SPEED),
        ):
            get_signal(f"ams-manual-{name}").write(f"webgui.{ui_pin}").read(f"{primary}.manual.{name}")
        get_signal("ams-manual-stop").write(f"webgui.{c.PIN_MANUAL_STOP}").read(f"{primary}.manual.stop-mode")
        for name, ui_pin in (
            ("done", c.PIN_MANUAL_DONE),
            ("error", c.PIN_MANUAL_ERROR),
            ("on-sensor", c.PIN_MANUAL_ON_SENSOR),
            ("moved", c.PIN_MANUAL_MOVED),
            ("error-code", c.PIN_MANUAL_ERROR_CODE),
        ):
            get_signal(f"ams-manual-{name}").write(f"{primary}.manual.{name}").read(f"webgui.{ui_pin}")
        get_signal("webgui-io-abort").write(f"webgui.{c.PIN_ABORT}").read(f"{IO_ABORT.gate}.in1")
        for slot in ams.slots:
            board = PinStringMapper.from_string(slot.step_pin).mcu_id
            pin = f"ams-slot-{slot.index}"
            if board:
                mode = f"{IoBoardRouterMapper.component_name(board)}.{pin}.mode"
                get_signal(f"{pin}-mode").write(mode).read(f"webgui.{pin}-mode")
            if slot.sensor_pin:
                get_signal(f"{pin}-sensor").read(f"webgui.{pin}-sensor")


__all__ = ["AmsWebguiMapper"]
