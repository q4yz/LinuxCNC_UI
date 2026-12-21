"""The io_board HAL component's logic (``io_board.board``) against the
simulated node: configuration, inputs, outputs, moves, link loss and
restart, and the command line the HAL compiler writes."""
from __future__ import annotations

import pytest
from io_board.board import RECONNECT_DELAY, BoardSpec, IoBoard, PinValue, default_pins
from io_board.protocol import FLAG_INPUT_INVERT, FLAG_OUTPUT_SAFE_HIGH
from io_board.sim import SimulatedNode


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


ARGS = [
    "--name", "ams", "--serial", "/dev/ttyUSB0",
    "--input", "door=PA_4:3", "--input", "sensor=PA_5:0",
    "--output", "light=PB_3:0", "--output", "fan=PB_4:2",
    "--motor", "slot1=PC_2,PB_9,PC_3:1",
]


def make(args: list[str] = ARGS) -> tuple[IoBoard, SimulatedNode, dict[str, PinValue], Clock]:
    clock = Clock()
    node = SimulatedNode(clock)
    spec = BoardSpec.from_args(args)
    pins = default_pins(spec)
    board = IoBoard(spec, pins, lambda: node, clock)
    return board, node, pins, clock


def sent(node: SimulatedNode) -> list[str]:
    """The commands without seq and checksum."""
    return [" ".join(line.rsplit(" *", 1)[0].split()[1:]) for line in node.lines]


def test_command_line_and_pins() -> None:
    spec = BoardSpec.from_args(ARGS)
    assert spec.configuration() == [
        "CLEAR", "MOTOR 0 PC_2 PB_9 PC_3 1", "INPUT 0 PA_4 3", "INPUT 1 PA_5 0",
        "OUTPUT 0 PB_3 0", "OUTPUT 1 PB_4 2", "COMMIT",
    ]
    names = {name for name, _, _ in spec.pins()}
    assert {"connected", "halt", "door.in", "door.in-not", "light.out", "slot1.start", "slot1.done"} <= names
    assert default_pins(spec)["slot1.stop-input"] == -1
    with pytest.raises(ValueError, match="used twice"):
        BoardSpec.from_args(["--name", "a", "--serial", "x", "--input", "x=PA_1", "--output", "x=PA_2"])
    with pytest.raises(ValueError, match="at most 8"):
        BoardSpec.from_args(["--name", "a", "--serial", "x", *[f"--output=o{i}=PA_{i}" for i in range(9)]])


def test_connects_configures_and_reads_inputs() -> None:
    board, node, pins, _ = make()
    node.levels[1] = True
    board.step()
    assert pins["connected"] is True
    assert sent(node)[:8] == ["HELLO", "CLEAR", "MOTOR 0 PC_2 PB_9 PC_3 1", "INPUT 0 PA_4 3", "INPUT 1 PA_5 0",
                              "OUTPUT 0 PB_3 0", "OUTPUT 1 PB_4 2", "COMMIT"]
    assert pins["sensor.in"] is True and pins["sensor.in-not"] is False
    assert pins["door.in"] is True, "door has ! (flags 3): a low level reads 1"
    node.levels[0] = True
    board.step()
    assert pins["door.in"] is False


def test_outputs_follow_their_pins() -> None:
    board, node, pins, _ = make()
    board.step()
    # fan: safe level high on the board until configured, then its pin (0)
    assert "SET 1 0" in sent(node) and node.output(1) is False and node.output(0) is False
    pins["light.out"] = True
    board.step()
    assert node.output(0) is True
    before = len(node.lines)
    board.step()
    assert sent(node)[before:] == ["STATUS"], "an unchanged output is not sent again"


def test_move_until_the_input_and_done() -> None:
    board, node, pins, clock = make()
    board.step()
    pins.update({"slot1.steps": 1000, "slot1.speed": 500.0, "slot1.stop-input": 1, "slot1.stop-level": True,
                 "slot1.start": True})
    board.step()
    assert "MOVE 0 1000 500 0 1 1" in sent(node)
    assert pins["slot1.moving"] is True and pins["slot1.done"] is False
    clock.now += 0.5
    board.step()
    assert 200 <= pins["slot1.position"] <= 300 and pins["slot1.moving"] is True
    node.levels[1] = True  # the sensor sees the filament
    clock.now += 0.1
    board.step()
    assert pins["slot1.moving"] is False and pins["slot1.done"] is True and pins["slot1.on-input"] is True
    assert pins["slot1.enabled"] is True
    pins["slot1.start"] = False
    node.levels[1] = False
    board.step()
    pins["slot1.start"] = True  # a new rising edge, a new move
    board.step()
    assert pins["slot1.done"] is False and pins["slot1.moving"] is True
    assert sent(node).count("MOVE 0 1000 500 0 1 1") == 2


def test_busy_start_sets_error_and_stop_halt() -> None:
    board, node, pins, clock = make()
    board.step()
    pins.update({"slot1.steps": -5000, "slot1.speed": 100.0, "slot1.start": True})
    board.step()
    assert node.lines[-2].split()[1:6] == ["MOVE", "0", "-5000", "100", "0"]
    pins["slot1.stop"] = True
    board.step()
    clock.now += 1
    board.step()
    assert pins["slot1.moving"] is False and pins["slot1.done"] is True and pins["slot1.on-input"] is False
    pins.update({"slot1.start": False, "slot1.stop": False})
    board.step()
    pins["slot1.start"] = True
    board.step()
    pins.update({"slot1.start": False})
    board.step()
    pins["slot1.start"] = True  # still moving: the board says busy
    board.step()
    assert pins["slot1.error"] is True
    pins["halt"] = True
    board.step()
    assert "HALT" in sent(node)
    assert pins["slot1.moving"] is False and pins["slot1.enabled"] is False


def test_link_loss_inputs_low_then_reconnect() -> None:
    board, node, pins, clock = make()
    node.levels[1] = True
    board.step()
    assert pins["sensor.in"] is True
    node.unplug()
    board.step()
    assert pins["connected"] is False and pins["sensor.in"] is False and pins["sensor.in-not"] is True
    node.plugged = True
    board.step()
    assert pins["connected"] is False, "waits before the next attempt"
    clock.now += RECONNECT_DELAY
    pins["light.out"] = True
    board.step()
    assert pins["connected"] is True and pins["sensor.in"] is True
    assert node.output(0) is True


def test_lost_reply_is_retried_with_the_same_seq() -> None:
    board, node, pins, clock = make()
    board.step()
    pins.update({"slot1.steps": 10, "slot1.speed": 100.0, "slot1.start": True})
    node.drop_replies = 1
    def advancing() -> float:
        clock.now += 0.05
        return clock.now

    board._clock = advancing
    board.step()
    moves = [line for line in node.lines if " MOVE " in line]
    assert len(moves) == 2 and moves[0] == moves[1], "sent twice with one seq"
    assert pins["slot1.error"] is False and pins["connected"] is True


def test_board_restart_and_safe_are_configured_again() -> None:
    board, node, pins, _ = make()
    board.step()
    pins["light.out"] = True
    board.step()
    node.reset()  # the board restarted: unconfigured, its outputs off
    board.step()
    board.step()
    assert node.output(0) is True and pins["connected"] is True
    assert sent(node).count("COMMIT") == 2
    pins["slot1.enable"] = True
    board.step()
    node.go_safe()
    board.step()
    board.step()
    assert node.output(0) is True, "the output is sent again after the board went safe"
    assert sent(node).count("ENABLE 0 1") == 2, "and the enable"


def test_input_invert_and_safe_high_flags_reach_the_board() -> None:
    board, node, pins, _ = make(["--name", "b", "--serial", "x", f"--input=i=PA_1:{FLAG_INPUT_INVERT}",
                                 f"--output=o=PA_2:{FLAG_OUTPUT_SAFE_HIGH}"])
    board.step()
    assert pins["i.in"] is True, "an inverted input reads 1 at a low level"
    assert "OUTPUT 0 PA_2 2" in sent(node)


def test_component_creates_hal_pins_and_runs_on_the_simulator(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    import types

    from io_board import component

    made: dict[str, object] = {}
    pins: dict[str, tuple[int, int]] = {}

    class FakeComponent(dict[str, object]):
        def __init__(self, name: str) -> None:
            super().__init__()
            made["name"], made["ready"], made["exit"] = name, False, False

        def newpin(self, name: str, kind: int, direction: int) -> None:
            pins[name] = (kind, direction)
            self[name] = 0

        def ready(self) -> None:
            made["ready"] = True

        def exit(self) -> None:
            made["exit"] = True

    fake = types.SimpleNamespace(component=FakeComponent, HAL_BIT=1, HAL_S32=2, HAL_FLOAT=3, HAL_IN=16, HAL_OUT=32)
    monkeypatch.setitem(sys.modules, "hal", fake)
    sleeps = iter(range(3))

    def sleep(seconds: float) -> None:
        if next(sleeps, None) is None:
            raise KeyboardInterrupt

    monkeypatch.setattr(component.time, "sleep", sleep)
    with pytest.raises(KeyboardInterrupt):
        component.main(["--sim", *ARGS])
    assert made["name"] == "io-ams" and made["ready"] is True and made["exit"] is True
    assert pins["door.in"] == (1, 32) and pins["slot1.steps"] == (2, 16) and pins["slot1.speed"] == (3, 16)


def test_cmd_port_level_ack_and_stop_ext_level_trigger() -> None:
    board, node, pins, clock = make([
        "--name", "ams", "--serial", "/dev/ttyUSB0",
        "--motor=slot0=PC_2,PB_9,PC_3:0:0:100:500",
    ])
    board.step()
    assert pins["cmd.done"] is True

    # Stop-by-level: sensor already TRUE when stop-mode=1 -> ack (done=False), then done=True after start cleared
    pins["slot0.stop-ext"] = True
    pins.update({"cmd.motor": 0.0, "cmd.distance": 50.0, "cmd.speed": 20.0, "cmd.stop-mode": 1.0, "cmd.start": True})
    board.step()
    assert pins["cmd.done"] is False  # ack!
    pins["cmd.start"] = False
    board.step()
    assert pins["cmd.done"] is True and pins["cmd.on-sensor"] is True and pins["cmd.moved"] == 0.0
    assert pins["cmd.error"] is False

    # Sensor clears -> move starts, done drops False (ack), then sensor triggers mid-move -> STOP + moved reported
    pins["slot0.stop-ext"] = False
    pins.update({"cmd.distance": 100.0, "cmd.speed": 10.0, "cmd.stop-mode": 1.0, "cmd.start": True})
    board.step()
    assert pins["cmd.done"] is False
    pins["cmd.start"] = False
    clock.now += 0.5
    board.step()
    assert pins["cmd.done"] is False
    pins["slot0.stop-ext"] = True
    board.step()
    clock.now += 0.1
    board.step()
    assert pins["cmd.done"] is True and pins["cmd.on-sensor"] is True and pins["cmd.moved"] > 0.0


def test_enable_gate_abort_and_manual_preemption() -> None:
    board, node, pins, clock = make([
        "--name", "ams", "--serial", "/dev/ttyUSB0",
        "--motor=slot0=PC_2,PB_9,PC_3:0:0:100:500",
    ])
    board.step()

    # Start a manual move, then preempt it with a program cmd move
    pins.update({"manual.motor": 0.0, "manual.distance": 100.0, "manual.speed": 10.0, "manual.stop-mode": 0.0, "manual.start": True})
    board.step()
    assert pins["manual.done"] is False
    pins["manual.start"] = False

    pins.update({"cmd.motor": 0.0, "cmd.distance": 20.0, "cmd.speed": 10.0, "cmd.stop-mode": 0.0, "cmd.start": True})
    board.step()
    assert pins["manual.done"] is True and pins["manual.error"] is True and pins["manual.error-code"] == 3.0
    assert pins["cmd.done"] is False
    pins["cmd.start"] = False

    # E-stop gate (enable=False) halts active cmd move with ERR_GATED (2)
    pins["enable"] = False
    board.step()
    assert pins["cmd.done"] is True and pins["cmd.error"] is True and pins["cmd.error-code"] == 2.0

    # Abort pin refuses starts while TRUE (ack low, then done+error after start cleared)
    pins["enable"] = True
    pins["abort"] = True
    board.step()
    pins["cmd.start"] = True
    board.step()
    assert pins["cmd.done"] is False
    pins["cmd.start"] = False
    board.step()
    assert pins["cmd.done"] is True and pins["cmd.error"] is True and pins["cmd.error-code"] == 3.0
