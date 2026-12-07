"""The AMS ([ams]): the node protocol, the client against the simulated
node, and a whole tool change through AceService's HAL hand-over."""
from __future__ import annotations

import asyncio

import pytest
from models.machineconfig.HardwareJsonModels import AmsJson, AmsSlotJson
from services.filament.AceService import AcePins, AceService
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
from tests.test_ace_changer import config as ace_config
from tests.test_ace_service import FakePin, until

SPM = 100.0  # steps per mm of every simulated slot


def config(slots: int = 4, **overrides):
    ams = AmsJson(baud=115200, accel=500, slots=[
        AmsSlotJson(index=i, step_pin=f"PB_{i}", dir_pin=f"!PC_{i}", enable_pin="!PC_13",
                    sensor_pin=f"^PA_{i}", steps_per_mm=SPM)
        for i in range(slots)])
    return ace_config(serial="sim", bowden_length=600, approach_length=50, unload_length=650,
                      feed_speed=100, retract_speed=100, approach_speed=50, ams=ams, **overrides)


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
        with pytest.raises(AmsError, match="no dryer"):
            await client.start_drying(40, 60)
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
        pins = AcePins(request=FakePin(False), slot=FakePin(0.0), done=FakePin(False), error=FakePin(False),
                       current=FakePin(-1.0))

        def sensor(name):
            return {"toolhead": sim.filament_at(cfg.bowden_length), "hub": sim.filament_at(50)}.get(name)

        service = AceService(transport_factory=lambda _cfg: sim, sensor=sensor, pins=pins, config=cfg,
                             state_file=tmp_path / "ams_state.json", poll_s=0.005)
        await service.start()
        service.changer._poll_s = 0.002
        assert await service.client.wait_connected(2)
        state = service.state()
        assert state.kind == "ams" and state.slot_count == 4 and not state.has_dryer and state.connected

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

        # no T4 on a 4-slot AMS; the dryer commands are refused
        with pytest.raises(Exception, match="no dryer"):
            await service.start_drying(40, 60)
        await service.stop()

    run(go())
