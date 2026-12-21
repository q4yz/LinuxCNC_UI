"""The AMS ([ams]) as a pure HAL-pin service driving io-<board>.manual.* against
the single io_board simulator (io_board.sim.SimulatedNode)."""
from __future__ import annotations

import asyncio

import pytest
from io_board.board import BoardSpec, IoBoard, default_pins
from io_board.sim import SimulatedNode
from models.machineconfig.HardwareJsonModels import Ams, AmsSlotJson
from services.filament.AmsService import AmsPins, AmsService


class DictPin:
    """Thin pin adapter backed by a shared HAL signal dict."""

    def __init__(self, store: dict, key: str) -> None:
        self._store = store
        self._key = key

    def get_value(self):
        return self._store[self._key]

    def set_value(self, value) -> None:
        self._store[self._key] = value


def _ams_config(slots: int = 2) -> Ams:
    return Ams(
        toolhead_sensor="toolhead",
        hub_sensor="hub",
        bowden_length=600.0,
        feed_speed=100.0,
        retract_speed=100.0,
        approach_length=50.0,
        approach_speed=50.0,
        unload_length=650.0,
        timeout=30.0,
        park_x=0.0,
        park_y=0.0,
        z_lift=5.0,
        cutter=False,
        cutter_speed=50.0,
        cut_retract=30.0,
        sensor_to_nozzle=60.0,
        load_speed=5.0,
        purge_length=40.0,
        purge_speed=3.0,
        accel=500.0,
        slots=[
            AmsSlotJson(
                index=i,
                step_pin=f"ams:PB{i}",
                dir_pin=f"!ams:PC{i}",
                enable_pin="!ams:PC13",
                sensor_pin=f"^ams:PA{i}",
                steps_per_mm=100.0,
            )
            for i in range(slots)
        ],
    )


def _wire_service_and_board(tmp_path):
    cfg = _ams_config(slots=2)
    spec = BoardSpec.from_args([
        "--name=ams",
        "--serial=sim",
        "--input=pa0=PA_0:2",
        "--input=pa1=PA_1:2",
        "--motor=ams-slot-0=PB_0,PC_0,PC_13:1:0:100:500",
        "--motor=ams-slot-1=PB_1,PC_1,PC_13:1:1:100:500",
    ])
    hal_pins = default_pins(spec)
    hal_pins["ams-current"] = -1.0
    sim = SimulatedNode()
    board = IoBoard(spec, hal_pins, lambda: sim)

    pins = AmsPins(
        connected=DictPin(hal_pins, "connected"),
        current=DictPin(hal_pins, "ams-current"),
        abort=DictPin(hal_pins, "abort"),
        manual_start=DictPin(hal_pins, "manual.start"),
        manual_motor=DictPin(hal_pins, "manual.motor"),
        manual_distance=DictPin(hal_pins, "manual.distance"),
        manual_speed=DictPin(hal_pins, "manual.speed"),
        manual_stop=DictPin(hal_pins, "manual.stop-mode"),
        manual_done=DictPin(hal_pins, "manual.done"),
        manual_error=DictPin(hal_pins, "manual.error"),
        manual_on_sensor=DictPin(hal_pins, "manual.on-sensor"),
        manual_moved=DictPin(hal_pins, "manual.moved"),
        manual_error_code=DictPin(hal_pins, "manual.error-code"),
        slot_sensors={
            0: DictPin(hal_pins, "pa0.in"),
            1: DictPin(hal_pins, "pa1.in"),
        },
    )
    sensors = {"toolhead": False, "hub": False}
    service = AmsService(
        sensor=lambda name: sensors.get(name),
        pins=pins,
        config=cfg,
        state_file=tmp_path / "ams_state.json",
        poll_s=0.005,
    )
    return service, board, sim, hal_pins, sensors


def test_manual_feed_and_unwind_through_io_board(tmp_path):
    async def go():
        service, board, sim, hal_pins, sensors = _wire_service_and_board(tmp_path)
        await service.start()
        board.step()  # connect and configure
        sim.levels[0] = True  # slot 0 has filament, slot 1 empty
        board.step()

        st = service.state()
        assert st.configured and st.connected and st.slot_count == 2
        assert [(s.index, s.status) for s in st.slots] == [(0, "ready"), (1, "empty")]

        async def pump():
            while True:
                board.step()
                await asyncio.sleep(0.005)

        task = asyncio.create_task(pump())
        try:
            await service.feed(0, 10.0, 50.0)
            assert hal_pins["ams-slot-0.position"] == 1000
            await service.unwind(0, 4.0, 50.0)
            assert hal_pins["ams-slot-0.position"] == 600

            # E-stop gate refuses manual moves
            hal_pins["enable"] = False
            board.step()
            with pytest.raises(Exception, match="E-stop"):
                await service.feed(0, 5.0, 50.0)

            # Out of E-stop, abort pin refuses manual moves
            hal_pins["enable"] = True
            service.abort_all(True)
            board.step()
            with pytest.raises(Exception, match="aborted"):
                await service.feed(0, 5.0, 50.0)
            service.abort_all(False)
            board.step()

            # set_current updates HAL pin and persists
            service.set_current(1)
            assert hal_pins["ams-current"] == 1.0
            assert service.state().current_slot == 1
        finally:
            task.cancel()
            await service.stop()

    asyncio.run(asyncio.wait_for(go(), 15))


def test_translate_mdi_and_validation(tmp_path):
    service, _, _, _, _ = _wire_service_and_board(tmp_path)
    assert service.translate_mdi("T0") == "M640 P0"
    assert service.translate_mdi("AMS_CHANGE_TOOL TOOL=1") == "M640 P1"
    assert service.translate_mdi("G0 X10") == "G0 X10"
