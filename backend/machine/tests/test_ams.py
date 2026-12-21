"""The AMS ([ams]): the node protocol, the client against the simulated
node, and a whole tool change through AmsService's HAL hand-over."""
from __future__ import annotations

import asyncio
import time

import pytest
from models.machineconfig.HardwareJsonModels import Ams, AmsSlotJson
from services.filament.AmsService import AmsPins, AmsService
from services.filament.ams import (
    AmsClient,
    AmsError,
    AmsStatus,
    checksum,
    encode_line,
    parse_line,
    pin_flags,
)
from services.filament.ams.sim import SimulatedAmsNode

SPM = 100.0  # steps per mm of every simulated slot


class FakePin:
    def __init__(self, value=None):
        self.value = value

    def get_value(self):
        return self.value

    def set_value(self, value):
        self.value = value


async def until(predicate, timeout: float = 5.0):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.005)


def config(slots: int = 4, **overrides) -> Ams:
    defaults = dict(
        serial="sim",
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
        baud=115200,
        accel=500.0,
        slots=[
            AmsSlotJson(index=i, step_pin=f"PB_{i}", dir_pin=f"!PC_{i}", enable_pin="!PC_13",
                        sensor_pin=f"^PA_{i}", steps_per_mm=SPM)
            for i in range(slots)
        ],
    )
    defaults.update(overrides)
    return Ams(**defaults)


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 60))


# -- protocol ---------------------------------------------------------------- #

def test_lines_and_checksums():
    assert checksum("ab") == ord("a") ^ ord("b")
    line = encode_line(7, "MOVE 0 100 2000 0")
    assert line.startswith(b"7 MOVE 0 100 2000 0 *") and line.endswith(b"\n")
    body = "7 ok run 1 0 5:3"
    parsed = parse_line(f"{body} *{checksum(body):02X}\r\n")
    assert parsed is not None and parsed.seq == 7 and parsed.kind == "ok"
    status = AmsStatus.parse(parsed.fields)
    assert status.state == "run" and status.input(0) and not status.input(1)
    assert status.motors[0].position == 5 and status.motors[0].moving and status.motors[0].enabled
    assert parse_line(f"{body} *00") is None             # wrong checksum
    assert parse_line(body) is None                      # none
    event = parse_line(f"! boot ams 1 X *{checksum('! boot ams 1 X'):02X}")
    assert event is not None and event.seq is None and event.kind == "boot"
    assert pin_flags("!^PA_5") == ("PA_5", True, 1)
    assert pin_flags("~PB_1") == ("PB_1", False, 2)
    assert pin_flags("PC_2") == ("PC_2", False, 0)


# -- the client -------------------------------------------------------------- #

async def connected(cfg, sim):
    client = AmsClient(sim, cfg, request_timeout=0.2, reconnect_s=0.05)
    client.start()
    assert await client.wait_connected(2)
    return client


def test_client_configures_the_node():
    async def go():
        cfg = config(slots=2)
        sim = SimulatedAmsNode(cfg, speedup=50)
        client = await connected(cfg, sim)
        sent = [line.rsplit(" *", 1)[0].split(" ", 1)[1] for line in sim.lines]
        assert sent[:2] == ["HELLO", "CLEAR"]
        # dir inverted (bit 0), enable active low (no bit 1); sensor pull-up (2), not inverted
        assert "MOTOR 0 PB_0 PC_0 PC_13 1" in sent and "INPUT 0 PA_0 2" in sent
        assert "MOTOR 1 PB_1 PC_1 PC_13 1" in sent and "COMMIT" in sent
        assert client.info is not None and client.info.slots == 2 and "Simulated" in client.info.firmware
        status = await client.get_status()
        assert status.ready and [s.has_filament for s in status.slots] == [True, True]
        sim.slot_filament[1] = False
        assert [s.has_filament for s in (await client.get_status()).slots] == [True, False]
        await client.stop()

    run(go())


def test_client_moves_in_mm():
    async def go():
        cfg = config(slots=2)
        sim = SimulatedAmsNode(cfg, speedup=5)
        client = await connected(cfg, sim)
        await client.feed(1, 20, 10)                # 0.4 s at speedup 5
        assert sim.lines[-1].startswith(f"{client._seq} MOVE 1 2000 1000 50000 *")
        status = await client.get_status()
        assert not status.ready and status.action == "feeding"
        with pytest.raises(AmsError, match="busy"):
            await client.feed(1, 5, 10)
        await client.wait_ready(5)
        assert sim.filament_at(19.9)
        await client.unwind(1, 20, 100)
        assert "MOVE 1 -2000" in sim.lines[-1]
        await client.wait_ready(5)
        with pytest.raises(ValueError):
            await client.feed(2, 10, 10)            # no slot 2
        with pytest.raises(ValueError):
            await client.feed(0, 10, 0)
        await client.start_feed_assist(0)
        assert "ENABLE 0 0" in sim.lines[-1]
        await client.stop()
        assert any(" HALT " in line for line in sim.lines)

    run(go())


def test_client_retries_and_reconfigures_after_a_reset():
    async def go():
        cfg = config(slots=1)
        sim = SimulatedAmsNode(cfg, speedup=50)
        client = await connected(cfg, sim)

        # a lost reply: the same seq again, the node answers without running it twice
        real_write = sim.write
        drops = {"n": 1}

        async def lossy(data: bytes) -> None:
            await real_write(data)
            if b"MOVE" in data and drops["n"]:
                drops["n"] -= 1
                sim._out = b""                  # the reply is lost on the line
        sim.write = lossy
        await client.feed(0, 10, 50)
        moves = [line for line in sim.lines if " MOVE " in line]
        assert len(moves) == 2 and moves[0] == moves[1]
        await client.wait_ready(5)
        assert sim.filament_at(9.9) and not sim.filament_at(10.5)    # moved once

        # the node restarts: it says so, the client configures it again
        commits = sum(" COMMIT " in line for line in sim.lines)
        sim._state = "boot"
        sim._motors.clear()
        body = "! boot ams 1 Simulated"
        sim._out += f"{body} *{checksum(body):02X}\n".encode()
        await until(lambda: sum(" COMMIT " in line for line in sim.lines) > commits, 5)
        assert await client.wait_connected(2)
        await client.stop()

    run(go())


# -- the service: a tool change through the HAL hand-over ------------------------ #

def test_tool_change_through_the_hand_over(tmp_path):
    async def go():
        cfg = config()
        sim = SimulatedAmsNode(cfg, speedup=40)
        pins = AmsPins(request=FakePin(False), slot=FakePin(0.0), done=FakePin(False), error=FakePin(False),
                       current=FakePin(-1.0))

        def sensor(name):
            return {"toolhead": sim.filament_at(cfg.bowden_length), "hub": sim.filament_at(50)}.get(name)

        service = AmsService(transport_factory=lambda _cfg: sim, sensor=sensor, pins=pins, config=cfg,
                             state_file=tmp_path / "ams_state.json", poll_s=0.005)
        await service.start()
        service.changer._poll_s = 0.002
        assert await service.client.wait_connected(2)
        state = service.state()
        assert state.slot_count == 4 and state.connected

        # M640 P2: load slot 2 to the toolhead sensor, then the motor lets go
        pins.slot.value, pins.request.value = 2.0, True
        await until(lambda: pins.done.value, 30)
        assert pins.error.value is False and pins.current.value == 2.0, service.last_error
        assert sim.filament_at(cfg.bowden_length)
        assert any(" ENABLE 2 0 " in line for line in sim.lines)
        pins.request.value = False
        await until(lambda: not pins.done.value)

        # M640 P0: unload slot 2, load slot 0
        pins.slot.value, pins.request.value = 0.0, True
        await until(lambda: pins.done.value, 30)
        assert pins.error.value is False and pins.current.value == 0.0, service.last_error
        pins.request.value = False
        await until(lambda: not pins.done.value)

        # slot 3 empty: the change fails with a message
        sim.slot_filament[3] = False
        pins.slot.value, pins.request.value = 3.0, True
        await until(lambda: pins.done.value, 30)
        assert pins.error.value is True and "T3 has no filament" in service.last_error
        pins.request.value = False
        await until(lambda: not pins.done.value)

        await service.stop()

    run(go())


# -- protocol 2: the E-stop gate, analog input, the buffer ------------------------ #

def _sent(sim):
    return [line.rsplit(" *", 1)[0].split(" ", 1)[1] for line in sim.lines]


def test_status_v2_fields():
    status = AmsStatus.parse(("gated", "0", "0", "10:8", "20:16", "a0:5000", "a2:10000"))
    assert status.gated and status.motors[0].following and status.motors[1].limit_hit
    assert status.analog == {0: 0.5, 2: 1.0}
    assert not AmsStatus.parse(("run", "0", "0")).gated


def test_client_configures_gate_and_buffer():
    async def go():
        cfg = config(slots=2)
        cfg.enable_input = "^PA_8"
        cfg.buffer_sensor = "PA_5"
        sim = SimulatedAmsNode(cfg, speedup=50)
        client = await connected(cfg, sim)
        sent = _sent(sim)
        assert "GATE PA_8 2" in sent and "ADC 0 PA_5" in sent
        assert sent.index("GATE PA_8 2") < sent.index("COMMIT")
        sim.analog[0] = 0.25
        await client.get_status()
        assert client.buffer_value() == 0.25
        # FOLLOW from the buffer settings: neutral 0.5, tension 0.9, 10 mm/s, 50 mm, accel 500
        assert client.follow_command(1) == "FOLLOW 1 A0 5000 4000 1000 50000 5000"
        await client.stop()

    run(go())


def test_old_node_protocol():
    async def go():
        cfg = config(slots=1)
        sim = SimulatedAmsNode(cfg, speedup=50)
        import services.filament.ams.sim as sim_module

        original = sim_module.PROTOCOL_VERSION
        sim_module.PROTOCOL_VERSION = 1
        try:
            client = await connected(cfg, sim)  # a v1 node without the new keys: fine
            assert "protocol 1" in client.info.firmware
            await client.stop()
            cfg.enable_input = "PA_8"
            client = AmsClient(sim, cfg, request_timeout=0.2, reconnect_s=0.05)
            client.start()
            assert not await client.wait_connected(0.5)
            assert "update the AMS firmware" in client.last_error
            await client.stop()
        finally:
            sim_module.PROTOCOL_VERSION = original

    run(go())


def test_the_host_gate_halts_and_refuses():
    async def go():
        cfg = config(slots=2)
        sim = SimulatedAmsNode(cfg, speedup=5)
        client = await connected(cfg, sim)
        await client.feed(0, 100, 10)
        await client.set_enabled(False)
        assert "HALT" in _sent(sim)
        assert not (await client.get_status()).slots[0].status == "busy"
        assert (await client.get_status()).ready
        with pytest.raises(AmsError, match="E-stop"):
            await client.feed(0, 10, 10)
        await client.set_enabled(True)
        await client.feed(0, 1, 10)
        await client.stop()

    run(go())


def test_the_node_gate_refuses():
    async def go():
        cfg = config(slots=1)
        cfg.enable_input = "PA_8"
        sim = SimulatedAmsNode(cfg, speedup=50)
        client = await connected(cfg, sim)
        sim.gate_on = False
        await client.get_status()
        assert client.gated
        with pytest.raises(AmsError, match="enable input"):
            await client.feed(0, 10, 10)
        with pytest.raises(AmsError, match="gate"):  # the node refuses it as well
            await client.command("MOVE 0 100 100 0")
        sim.gate_on = True
        await client.get_status()
        await client.feed(0, 1, 10)
        await client.stop()

    run(go())


def test_follow_and_its_limit():
    async def go():
        cfg = config(slots=1)
        cfg.buffer_input = "PA_9"
        cfg.buffer_limit = 5.0
        sim = SimulatedAmsNode(cfg, speedup=1)
        events = []
        client = AmsClient(sim, cfg, request_timeout=0.2, reconnect_s=0.05,
                           on_event=lambda kind, fields: events.append((kind, fields)))
        client.start()
        assert await client.wait_connected(2)
        assert "INPUT 8 PA_9 0" in _sent(sim)
        await client.start_feed_assist(0)  # with a buffer: FOLLOW, not the motor let go
        assert client.following == 0 and "FOLLOW 0 I8 0 1 1000 50000 500" in _sent(sim)
        assert not any(line.startswith("ENABLE 0 0") for line in _sent(sim))
        sim.input_levels[8] = True       # the buffer under tension: full speed
        sim.tick(0.3)                    # 300 steps fed, under the 500-step limit
        await client.get_status()
        assert client.following == 0 and sim._motors[0].position == pytest.approx(300)
        sim.tick(0.3)                    # past it: a jam / the spool ran out
        await until(lambda: events)
        assert events == [("follow", ("0", "limit"))] and client.following is None
        with pytest.raises(AmsError, match="busy"):  # a following motor refuses MOVE ...
            sim._motors[0].follow = ("I8", 0, 1, 1.0, 0)
            await client.command("MOVE 0 1 1 0")
        await client.stop_feed_assist(0)  # ... stop_feed_assist only ends a FOLLOW it started
        await client.stop()

    run(go())


def test_e_stop_through_the_service(tmp_path):
    async def go():
        cfg = config(slots=2)
        cfg.buffer_input = "PA_9"
        sim = SimulatedAmsNode(cfg, speedup=1)
        pins = AmsPins(request=FakePin(False), slot=FakePin(0.0), done=FakePin(False), error=FakePin(False),
                       current=FakePin(-1.0), enable=FakePin(True))
        paused = []

        def sensor(name):
            return {"toolhead": sim.filament_at(cfg.bowden_length), "hub": sim.filament_at(50)}.get(name)

        service = AmsService(transport_factory=lambda _cfg: sim, sensor=sensor, pins=pins, config=cfg,
                             state_file=tmp_path / "ams_state.json", poll_s=0.005,
                             enable_linked=lambda: True, pause=lambda: paused.append(True))
        await service.start()
        assert await service.client.wait_connected(2)

        # E-stop on: ACE_FEED is refused
        pins.enable.value = False
        await until(lambda: not service.enabled)
        with pytest.raises(Exception, match="E-stop"):
            await service.feed(0, 10, 10)
        assert not service.state().enabled

        # reset: works again; a feed running, then E-stop: it stops
        pins.enable.value = True
        await until(lambda: service.enabled)
        await service.feed(0, 500, 10)
        assert service.client.status.status == "busy"
        pins.enable.value = False
        await until(lambda: not service.enabled)
        assert (await service.client.get_status()).ready

        # a change running when the E-stop comes: aborted, the NGC gets the error
        pins.enable.value = True
        await until(lambda: service.enabled)
        pins.slot.value, pins.request.value = 1.0, True
        await until(lambda: service.changing)
        await asyncio.sleep(0.05)
        pins.enable.value = False
        await until(lambda: pins.done.value)
        assert pins.error.value is True and "E-stop" in service.last_error
        pins.request.value = False
        await until(lambda: not pins.done.value)

        # a change while in E-stop is refused at once
        pins.request.value = True
        await until(lambda: pins.done.value)
        assert pins.error.value is True and "E-stop" in service.last_error
        pins.request.value = False
        await until(lambda: not pins.done.value)

        # loaded slot + buffer: following again after the reset; the limit pauses the print
        service.changer.set_current(1)
        pins.enable.value = True
        await until(lambda: service.client.following == 1)
        assert service.state().following
        service._on_node_event("follow", ("1", "limit"))
        await until(lambda: paused)
        assert "jam or the spool ran out" in service.last_error
        await service.stop()

    run(go())


def test_old_hal_without_the_gate(tmp_path):
    async def go():
        cfg = config(slots=1)
        sim = SimulatedAmsNode(cfg, speedup=50)
        pins = AmsPins(request=FakePin(False), slot=FakePin(0.0), done=FakePin(False), error=FakePin(False),
                       current=FakePin(-1.0), enable=FakePin(False))
        service = AmsService(transport_factory=lambda _cfg: sim, pins=pins, config=cfg,
                             state_file=tmp_path / "s.json", poll_s=0.005, enable_linked=lambda: False)
        await service.start()
        assert await service.client.wait_connected(2)
        await asyncio.sleep(0.05)
        assert service.enabled  # no 'ace-enable' signal: moves as before (with a warning)
        await service.feed(0, 1, 10)
        await service.stop()

    run(go())


# -- the explicit M-codes (M641 - M644) and the console's step commands ---------- #

def test_operations_through_the_hand_over_and_the_console(tmp_path):
    from core import filament_contract as c

    async def go():
        cfg = config(slots=2)
        cfg.buffer_input = "PA_9"
        sim = SimulatedAmsNode(cfg, speedup=40)
        pins = AmsPins(request=FakePin(False), slot=FakePin(0.0), done=FakePin(False), error=FakePin(False),
                       current=FakePin(-1.0), op=FakePin(0.0))

        def sensor(name):
            return {"toolhead": sim.filament_at(cfg.bowden_length), "hub": sim.filament_at(50)}.get(name)

        service = AmsService(transport_factory=lambda _cfg: sim, sensor=sensor, pins=pins, config=cfg,
                             state_file=tmp_path / "s.json", poll_s=0.005)
        await service.start()
        service.changer._poll_s = 0.002
        assert await service.client.wait_connected(2)

        async def op(code, slot):
            pins.op.value, pins.slot.value, pins.request.value = float(code), float(slot), True
            await until(lambda: pins.done.value, 30)
            failed = pins.error.value
            pins.request.value = False
            await until(lambda: not pins.done.value)
            return failed

        # M643 P0: to the sensor, not loaded, not following
        assert await op(c.OP_FEED, 0) is False, service.last_error
        assert sim.filament_at(cfg.bowden_length) and service.changer.current == c.NO_SLOT
        assert service.client.following is None
        sim._motors[0].position = 0.0   # wound back by hand
        # M642 P1: loaded, following the buffer
        assert await op(c.OP_LOAD, 1) is False, service.last_error
        assert pins.current.value == 1.0 and service.client.following == 1
        # M642 P0 while T1 is loaded: refused, the print pauses (error)
        assert await op(c.OP_LOAD, 0) is True and "unload it first (M641)" in service.last_error
        # M644 P0 / P1
        assert await op(c.OP_ASSIST, 0) is False and service.client.following is None
        assert await op(c.OP_ASSIST, 1) is False and service.client.following == 1
        # M641
        assert await op(c.OP_UNLOAD, -1) is False and pins.current.value == -1.0
        assert await op(c.OP_ASSIST, 1) is True and "no slot is loaded" in service.last_error

        # the same from a macro / the console (from a worker thread)
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, service.run_op_blocking, c.OP_LOAD, 0)
        assert service.changer.current == 0
        assert await loop.run_in_executor(None, service.run_command, "AMS_UNLOAD")
        assert service.changer.current == c.NO_SLOT
        with pytest.raises(Exception, match="INDEX"):
            service.run_command("AMS_LOAD")
        await service.stop()

    run(go())
