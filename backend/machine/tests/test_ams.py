"""The AMS ([ams]) as a pure HAL-pin service driving io-<board>.manual.* and
webgui.io-abort — no serial client, no Python io_board protocol."""
from __future__ import annotations

import threading
import time

import pytest
from core import motion_io
from exceptions import BadRequestError, ConflictError, ServiceUnavailableError
from models.AmsModels import AmsMaterial
from models.machineconfig.HardwareJsonModels import Ams
from services.filament.AmsService import AmsPins, AmsService


class _Pin:
    def __init__(self, value: object = 0) -> None:
        self.value = value

    def read(self) -> object:
        return self.value

    def write(self, value: object) -> None:
        self.value = value

    get = read
    set = write
    get_value = read
    set_value = write


class _FakeHal:
    """In-memory HAL responder for AmsPins implementing the level-ack handshake."""

    def __init__(self) -> None:
        self.pins = AmsPins(
            connected=_Pin(True),
            current=_Pin(-1.0),
            abort=_Pin(False),
            manual_start=_Pin(False),
            manual_motor=_Pin(0.0),
            manual_distance=_Pin(0.0),
            manual_speed=_Pin(0.0),
            manual_stop=_Pin(0.0),
            manual_done=_Pin(True),
            manual_error=_Pin(False),
            manual_on_sensor=_Pin(False),
            manual_moved=_Pin(0.0),
            manual_error_code=_Pin(0.0),
            slot_sensors={0: _Pin(True), 1: _Pin(False)},
        )
        self.moves: list[tuple[int, float, float, int]] = []
        self.abort_pulses = 0
        self.next_error: int = motion_io.ERR_OK
        self.next_on_sensor: bool = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        prev_start = False
        prev_abort = False
        pending_done = False
        while not self._stop.is_set():
            start = bool(self.pins.manual_start.get())
            abort = bool(self.pins.abort.get())
            if abort and not prev_abort:
                self.abort_pulses += 1
            prev_abort = abort

            if pending_done and not start:
                self.pins.manual_done.set(True)
                pending_done = False

            if start and not prev_start:
                motor = int(round(float(self.pins.manual_motor.get())))
                dist = float(self.pins.manual_distance.get())
                speed = float(self.pins.manual_speed.get())
                stop_mode = int(round(float(self.pins.manual_stop.get())))
                self.moves.append((motor, dist, speed, stop_mode))
                self.pins.manual_done.set(False)
                self.pins.manual_error.set(self.next_error != motion_io.ERR_OK)
                self.pins.manual_error_code.set(float(self.next_error))
                self.pins.manual_on_sensor.set(self.next_on_sensor)
                self.pins.manual_moved.set(0.0 if self.next_error else dist)
                pending_done = True
            prev_start = start
            time.sleep(0.002)

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=1.0)


def _ams() -> Ams:
    return Ams.model_validate({
        "toolhead_sensor": "toolhead_filament",
        "bowden_length": 500.0,
        "feed_speed": 25.0,
        "retract_speed": 25.0,
        "approach_length": 50.0,
        "approach_speed": 10.0,
        "unload_length": 550.0,
        "timeout": 30.0,
        "park_x": 0.0,
        "park_y": 0.0,
        "z_lift": 5.0,
        "cutter_speed": 20.0,
        "cut_retract": 5.0,
        "sensor_to_nozzle": 60.0,
        "load_speed": 10.0,
        "purge_length": 40.0,
        "purge_speed": 5.0,
        "accel": 500.0,
        "slots": [
            {"index": 0, "step_pin": "ams:PC2", "dir_pin": "ams:PB9", "enable_pin": "!ams:PC3", "sensor_pin": "^ams:PA5", "steps_per_mm": 141.59},
            {"index": 1, "step_pin": "ams:PB8", "dir_pin": "ams:PB7", "enable_pin": "!ams:PC3", "sensor_pin": "^ams:PA6", "steps_per_mm": 141.59},
        ],
    })


@pytest.mark.asyncio
async def test_ams_service_reads_status_and_runs_manual_feed(tmp_path):
    hal = _FakeHal()
    try:
        svc = AmsService(config=_ams(), pins=hal.pins, state_file=tmp_path / "ams.json", poll_s=0.002)
        st = svc.state()
        assert st.configured is True
        assert st.connected is True
        assert [s.status for s in st.slots] == ["ready", "empty"]

        await svc.feed(0, 25.0, 40.0)
        assert hal.moves == [(0, 25.0, 40.0, motion_io.STOP_NONE)]

        await svc.unwind(1, 15.0, 30.0)
        assert hal.moves[-1] == (1, -15.0, 30.0, motion_io.STOP_NONE)

        svc.abort_all(True)
        time.sleep(0.01)
        svc.abort_all(False)
        assert hal.abort_pulses >= 1
    finally:
        hal.stop()


@pytest.mark.asyncio
async def test_ams_service_surfaces_gated_error(tmp_path):
    from exceptions import ConflictError

    hal = _FakeHal()
    try:
        hal.next_error = motion_io.ERR_GATED
        svc = AmsService(config=_ams(), pins=hal.pins, state_file=tmp_path / "ams.json", poll_s=0.002)
        with pytest.raises(ConflictError, match="E-stop"):
            await svc.feed(0, 10.0, 20.0)
    finally:
        hal.stop()


def test_the_material_of_a_slot_is_stored_and_reported(tmp_path):
    path = tmp_path / "materials.json"
    svc = AmsService(config=_ams(), state_file=tmp_path / "ams.json", materials_file=path)
    assert svc.state().slots[0].material is None

    petg = AmsMaterial(material="PETG", color="#FF8800", nozzle_temp=240, bed_temp=75)
    svc.set_material(1, petg)
    assert [s.material for s in svc.state().slots] == [None, petg]

    again = AmsService(config=_ams(), state_file=tmp_path / "ams.json", materials_file=path)
    assert again.state().slots[1].material == petg
    again.set_material(1, None)
    assert again.state().slots[1].material is None

    with pytest.raises(BadRequestError):
        svc.set_material(2, petg)
    with pytest.raises(ConflictError):
        AmsService(materials_file=path).set_material(0, petg)


@pytest.mark.parametrize("bad", [{"material": ""}, {"material": 'PLA"'}, {"material": "PLA", "color": "red"},
                                 {"material": "PLA", "nozzle_temp": 900}])
def test_a_material_the_slicer_could_not_read_is_refused(bad):
    with pytest.raises(ValueError):
        AmsMaterial.model_validate(bad)


def test_the_ngc_records_the_loaded_slot(tmp_path):
    hal = _FakeHal()
    try:
        service = AmsService(config=_ams(), pins=hal.pins, state_file=tmp_path / "ams.json")
        service._busy = True  # a manual move while the print is paused must not lose it
        service.record_current(1)
        assert hal.pins.current.get() == 1.0 and service.state().current_slot == 1
        assert service._stored_slot() == 1
        service.record_current(-2)
        assert service.state().current_slot == -2
        with pytest.raises(BadRequestError):
            service.record_current(2)
    finally:
        hal.stop()
    with pytest.raises(ConflictError):
        AmsService(state_file=tmp_path / "none.json").record_current(0)


@pytest.mark.parametrize("analog, switch, tension, shown", [
    (0.4567, None, 0.9, 0.4567),   # [analog_input]
    (0.0, None, 0.9, 0.0),         # a reading of 0 is a reading
    (None, True, 0.9, True),       # [input_pin]: on = under tension
    (None, True, 0.1, False),      # ... reversed, as ams_feed.comp reads it
    (None, None, 0.9, None),       # unreadable
])
def test_the_card_gets_the_buffer_reading(tmp_path, analog, switch, tension, shown):
    config = _ams().model_copy(update={"buffer": "ams_buffer", "buffer_tension": tension})
    asked: list[str] = []
    service = AmsService(
        config=config, state_file=tmp_path / "ams.json",
        analog=lambda name: (asked.append(name), analog)[1],
        sensor=lambda name: switch if name == "ams_buffer" else None,
    )
    buffer = service.state().buffer
    assert buffer == shown and type(buffer) is type(shown)
    assert asked == ["ams_buffer"]
    assert AmsService(config=_ams(), state_file=tmp_path / "ams.json").state().buffer is None


def test_following_and_enabled_are_the_real_state(tmp_path):
    hal = _FakeHal()
    try:
        task = [4]
        service = AmsService(config=_ams(), pins=hal.pins, state_file=tmp_path / "ams.json", task_state=lambda: task[0])
        assert service.state().following is False  # a HAL without the mode pins
        hal.pins.slot_modes = {0: _Pin(0), 1: _Pin(1)}
        assert (service.state().following, service.state().enabled) == (False, True)  # a move is no following
        hal.pins.slot_modes[1].set(2)
        assert service.state().following is True
        for task[0], enabled in ((1, False), (2, True), (3, True)):  # E-stop; reset; off
            assert service.state().enabled is enabled
    finally:
        hal.stop()


@pytest.mark.parametrize("command, current, homed, homes", [
    ("M640 P0", -1, False, True),
    ("M640 P-1", 0, False, True),
    ("M640 P0", -1, True, False),    # X / Y are homed
    ("M640 P0", 0, False, False),    # already loaded: the head stays
    ("M640 P0", -2, False, False),   # unknown slot: the NGC refuses it
    ("M641", 0, False, False),       # only the AMS motor moves
    ("G0 X10", -1, False, False),
])
def test_a_typed_change_homes_x_and_y_first(tmp_path, monkeypatch, command, current, homed, homes):
    import services.motion.HomingRoutineService as homing

    started = []
    fake = type("Homing", (), {"xy_homed": lambda self: homed, "start_xy": lambda self, then: started.append(then)})()
    monkeypatch.setattr(homing, "get_homing_routine_service", lambda: fake)
    svc = AmsService(config=_ams(), state_file=tmp_path / "ams.json")
    svc._current = current
    then = lambda: None  # noqa: E731
    assert svc.home_xy_first(command, then) is homes
    assert started == ([then] if homes else [])


@pytest.mark.parametrize("temp, homes", [(25.0, False), (199.9, False), (200.0, True), (None, True)])
def test_a_cold_nozzle_is_refused_before_homing(tmp_path, monkeypatch, temp, homes):
    import services.motion.HomingRoutineService as homing
    from models.machineconfig.HardwareJsonModels import Tool

    started = []
    fake = type("Homing", (), {"xy_homed": lambda self: False, "start_xy": lambda self, then: started.append(then)})()
    monkeypatch.setattr(homing, "get_homing_routine_service", lambda: fake)
    svc = AmsService(config=_ams(), state_file=tmp_path / "ams.json", nozzle_temp=lambda: temp)
    svc._nozzle = Tool(id="heater_extruder", type="extruder", sensor="extruder", min_extrude_temp=200.0)
    assert svc.home_xy_first("M640 P0", lambda: None) is homes
    assert bool(started) is homes
