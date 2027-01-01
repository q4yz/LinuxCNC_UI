"""The ``[homing_override]`` routine runner (`HomingRoutineService`):
MDI lines and ``G28`` home steps in order, stopping at the first failure,
and the "home first" program guard."""
from __future__ import annotations

import pytest

import services.motion.HomingRoutineService as module
import services.program.MacroExecutionService as macro_module
from exceptions import BadRequestError, ConflictError
from hardware.Connection import MachineState

ROUTINE = "G91\nG0 Z5\nG90\nG28 X\nG28 Y\nG53 G0 X100 Y100\nG28 Z"
AXES = [
    {"id": "x", "joint_numbers": [0]},
    {"id": "y", "joint_numbers": [1, 2]},  # a gantry: two joints, homed together
    {"id": "z", "joint_numbers": [3]},
]


class FakeConfig:
    def __init__(self, override):
        self.payload = {"homing_override": override, "axes": AXES}

    def load_payload(self):
        return self.payload

    def get_axes(self):
        return AXES


class FakeStat:
    def __init__(self, joints=4):
        self.estop = False
        self.task_state = MachineState.ON.value
        self.task_mode = 3  # MDI
        self.interp_state = 1  # idle
        self.homed = [0] * joints
        self.joint = [{"homing": 0} for _ in range(joints)]

    def poll(self):
        pass


@pytest.fixture
def machine(monkeypatch):
    stat = FakeStat()
    calls: list[tuple] = []
    unhomeable: set[int] = set()

    def execute_sync_cmd(name, timeout=0, *args):
        calls.append((name, *args))
        if name == "unhome":
            stat.homed[args[0]] = 0
        if name == "home":
            joint = args[0]
            joints = range(len(stat.homed)) if joint == -1 else [1, 2] if joint == 1 else [joint]
            for j in joints:
                if j not in unhomeable:
                    stat.homed[j] = 1
        return {"status": "success"}

    def dispatch_mdi(line, ack_timeout=1.0):
        calls.append(("mdi", line))
        return None

    monkeypatch.setattr(module, "execute_sync_cmd", execute_sync_cmd)
    monkeypatch.setattr(module, "dispatch_mdi", dispatch_mdi)
    monkeypatch.setattr(module, "get_stat_channel", lambda: stat)
    monkeypatch.setattr(module, "HOME_START_GRACE_S", 0.05)
    monkeypatch.setattr(module, "_POLL_S", 0)
    monkeypatch.setattr(macro_module, "_IDLE_POLL_S", 0)
    events: list[tuple[str, str]] = []

    class Console:
        def log_event(self, message, level=None, source=None):
            events.append((str(level), message))

    monkeypatch.setattr(module, "get_console_logger", lambda: Console())

    class Macros:
        running = False

        def is_running(self):
            return self.running

    macros = Macros()

    def service(override={"gcode": ROUTINE, "axes": "xyz"}):
        return module.HomingRoutineService(config=FakeConfig(override), macros=macros)

    return type("M", (), {"stat": stat, "calls": calls, "events": events, "unhomeable": unhomeable,
                          "service": staticmethod(service), "macros": macros})


def _run(service):
    service.start()
    service.join(timeout=5)


def test_routine_runs_in_order(machine):
    _run(machine.service())
    flat = [c for c in machine.calls if c[0] in ("mdi", "home")]
    assert flat == [
        ("mdi", "G91"), ("mdi", "G0 Z5"), ("mdi", "G90"),
        ("home", 0), ("home", 1), ("mdi", "G53 G0 X100 Y100"), ("home", 3),
    ]
    # Every home is sent in MANUAL mode, joint mode.
    i = machine.calls.index(("home", 0))
    assert machine.calls[i - 2:i] == [("mode", module._MODE_MANUAL), ("teleop_enable", 0)]
    assert machine.stat.homed == [1, 1, 1, 1]
    assert machine.events[-1][1] == "Homing routine finished."


def test_bare_g28_homes_every_joint(machine):
    _run(machine.service({"gcode": "G0 Z5\nG28", "axes": "xyz"}))
    assert ("home", -1) in machine.calls
    assert machine.stat.homed == [1, 1, 1, 1]


def test_stops_at_a_joint_that_does_not_home(machine):
    machine.unhomeable.add(1)  # Y's switch is never reached
    _run(machine.service())
    assert ("home", 3) not in machine.calls
    assert ("mdi", "G53 G0 X100 Y100") not in machine.calls
    level, message = machine.events[-1]
    assert "aborted" in message and "'G28 Y'" in message and "joint(s) 1, 2" in message


def test_estop_stops_the_routine(machine):
    real = module.dispatch_mdi

    def estop_on_g90(line, ack_timeout=1.0):
        if line == "G90":
            machine.stat.estop = True
        return real(line, ack_timeout)

    module.dispatch_mdi = estop_on_g90
    try:
        _run(machine.service())
    finally:
        module.dispatch_mdi = real
    assert not any(c[0] == "home" for c in machine.calls)
    assert "E-Stop" in machine.events[-1][1]


def test_start_checks_the_machine(machine):
    with pytest.raises(BadRequestError):
        machine.service(None).start()
    machine.stat.task_state = MachineState.OFF.value
    with pytest.raises(BadRequestError):
        machine.service().start()
    machine.stat.task_state = MachineState.ON.value
    machine.macros.running = True
    with pytest.raises(ConflictError):
        machine.service().start()


def test_applies_to(machine):
    service = machine.service({"gcode": ROUTINE, "axes": "z"})
    assert service.applies_to("all") and service.applies_to("z")
    assert not service.applies_to("x")
    assert not machine.service(None).applies_to("all")


def test_program_guard(machine):
    service = machine.service()
    with pytest.raises(ConflictError, match="joint\\(s\\) 0, 1, 2, 3"):
        service.require_homed()
    machine.stat.homed = [1, 1, 1, 1]
    service.require_homed()
    # Without a routine LinuxCNC enforces homing itself: no guard.
    machine.stat.homed = [0, 0, 0, 0]
    machine.service(None).require_homed()


def test_home_button_runs_the_routine(machine, monkeypatch):
    from services.motion.AxisService import AxisService

    service = machine.service({"gcode": ROUTINE, "axes": "z"})
    monkeypatch.setattr(module, "get_homing_routine_service", lambda: service)
    started = []
    monkeypatch.setattr(service, "start", lambda: started.append(True))
    AxisService().home_single_axes("all")
    AxisService().home_single_axes("z")
    assert started == [True, True]


def test_switchless_axis_is_homed_in_place_at_the_end(machine):
    axes = AXES + [{"id": "a", "joint_numbers": [4]}]
    machine.stat.homed = [0] * 5
    machine.stat.joint = [{"homing": 0} for _ in range(5)]
    service = machine.service({"gcode": ROUTINE, "axes": "xyz", "home_in_place": ["a"]})
    service._config.payload["axes"] = axes
    service._config.get_axes = lambda: axes
    _run(service)
    homes = [c for c in machine.calls if c[0] == "home"]
    assert homes == [("home", 0), ("home", 1), ("home", 3), ("home", 4)]
    assert machine.stat.homed == [1] * 5
    assert machine.events[-1][1] == "Homing routine finished."


def test_switchless_axis_is_rehomed_even_when_already_homed(machine):
    """The extruder keeps the last print's A (thousands of mm) unless it is
    homed in place again: the next print would wind it all back."""
    axes = AXES + [{"id": "a", "joint_numbers": [4]}]
    machine.stat.homed = [1] * 5  # the second print: everything homed already
    machine.stat.joint = [{"homing": 0} for _ in range(5)]
    service = machine.service({"gcode": ROUTINE, "axes": "xyz", "home_in_place": ["a"]})
    service._config.payload["axes"] = axes
    service._config.get_axes = lambda: axes
    _run(service)
    homes = [c for c in machine.calls if c[0] == "home"]
    assert homes[-1] == ("home", 4)


def test_joints_left_outside_their_limits_are_unhomed_first(machine):
    """A following-error stop left X / Y homed a little below 0: LinuxCNC
    refused the routine's own first move (G0 Z5). They are unhomed first."""
    machine.stat.homed = [1, 1, 1, 1]
    limits = {"min_position_limit": 0.0, "max_position_limit": 200.0, "homing": 0}
    machine.stat.joint = [{**limits, "output": -0.4}, {**limits, "output": 50.0},
                          {**limits, "output": 50.0}, {**limits, "output": 201.0}]
    service = machine.service({"gcode": ROUTINE, "axes": "xyz"})
    _run(service)
    calls = machine.calls
    unhomed = [c for c in calls if c[0] == "unhome"]
    assert unhomed == [("unhome", 0), ("unhome", 3)]
    first_mdi = next(i for i, c in enumerate(calls) if c[0] == "mdi")
    assert calls.index(("unhome", 3)) < first_mdi
    assert any("Joint 0 was outside its limits" in text for _, text in machine.events)
    assert machine.events[-1][1] == "Homing routine finished."


# -- Z homed on the probe (probe:z_virtual_endstop) ---------------------------- #

VIRTUAL = {"speed": 5.0, "second_speed": 2.5, "retract": 5.0, "distance": 255.0}


@pytest.fixture
def probe_machine(machine, monkeypatch):
    import services.motion.Probing as probing

    def dispatch(line, ack_timeout=1.0):
        machine.calls.append(("mdi", line))
        if "G38.2" in line:
            machine.stat.probe_tripped = True
        return None

    monkeypatch.setattr(probing, "dispatch_mdi", dispatch)
    machine.stat.probe_tripped = False
    machine.stat.probe_val = 0

    def service(override=None):
        s = machine.service(override)
        s._config.payload["z_virtual_endstop"] = VIRTUAL
        return s

    machine.vservice = service
    return machine


def test_virtual_z_is_linuxcncs_own_homing(probe_machine):
    """Z homes with LinuxCNC's homing on the probe switch (gated off
    motion.probe-input in HAL), no G38.2 search: from an unhomed Z the soft
    limits refuse it ("Probe move would exceed Z's negative limit")."""
    _run(probe_machine.vservice({"gcode": "G28 Z", "axes": "z"}))
    calls = [c for c in probe_machine.calls if c[0] in ("mdi", "home", "unhome")]
    assert calls == [("home", 3)]
    assert probe_machine.events[-1][1] == "Homing routine finished."


def test_bare_g28_homes_z_last_on_the_probe(probe_machine):
    _run(probe_machine.vservice({"gcode": "G28", "axes": "xyz"}))
    homes = [c for c in probe_machine.calls if c[0] == "home"]
    assert homes == [("home", 0), ("home", 1), ("home", 3)]  # X, Y (gantry), then Z — never home(-1)


def test_home_buttons_use_the_probe_without_a_routine(probe_machine, monkeypatch):
    from services.motion.AxisService import AxisService

    service = probe_machine.vservice(None)
    monkeypatch.setattr(module, "get_homing_routine_service", lambda: service)
    started = []
    monkeypatch.setattr(service, "start", lambda steps=None: started.append(steps))
    AxisService().home_single_axes("all")
    AxisService().home_single_axes("z")
    assert [s[0].axes for s in started] == [(), ("Z",)]
    assert service.handles("all") and service.handles("z") and not service.handles("x")


def test_program_guard_with_a_virtual_z(probe_machine):
    with pytest.raises(ConflictError):
        probe_machine.vservice(None).require_homed()


# -- Z always homes at the same place (safe_z_home) --------------------------- #

SAFE = {"x": 110.0, "y": 95.0, "speed": 50.0, "z_hop": 0.0, "z_hop_speed": 15.0}


def _flat(machine):
    return [c for c in machine.calls if c[0] in ("mdi", "home")]


def test_a_bare_g28_homes_z_at_the_z_home_position(machine):
    """The first home used to touch Z down where X / Y had homed (the corner)."""
    service = machine.service({"gcode": "G28", "axes": "xyz"})
    service._config.payload["safe_z_home"] = SAFE
    _run(service)
    flat = _flat(machine)
    move = ("mdi", "G53 G1 X110 Y95 F3000")
    assert flat.index(("home", 0)) < flat.index(move) and flat.index(("home", 1)) < flat.index(move)
    assert flat.index(move) < flat.index(("home", 3))
    assert flat[-1] == ("home", 3)


def test_g28_z_alone_homes_x_y_first_when_they_are_not_homed(machine):
    service = machine.service({"gcode": "G28 Z", "axes": "z"})
    service._config.payload["safe_z_home"] = SAFE
    _run(service)
    assert _flat(machine) == [("home", 0), ("home", 1), ("mdi", "G53 G1 X110 Y95 F3000"), ("home", 3)]


def test_g28_z_with_x_y_homed_only_moves_there_and_lifts_first(machine):
    machine.stat.homed = [1, 1, 1, 0]
    service = machine.service({"gcode": "G28 Z", "axes": "z"})
    service._config.payload["safe_z_home"] = {**SAFE, "z_hop": 5.0}
    _run(service)
    assert _flat(machine) == [
        ("mdi", "G91 G1 Z5 F900"), ("mdi", "G90"), ("mdi", "G53 G1 X110 Y95 F3000"), ("home", 3),
    ]


def test_without_safe_z_home_nothing_changes(machine):
    _run(machine.service({"gcode": "G28 Z", "axes": "z"}))
    assert _flat(machine) == [("home", 3)]


def test_mdi_wait_holds_until_the_move_is_done():
    """Right after the dispatch the interpreter can still read idle while
    the command is executing: the wait must hold, or the next step (homing
    Z) cancels the move to the Z home position."""
    from hardware.Connection import MachineMode, MachineState, RcsStatus
    from services.program.MacroExecutionService import MacroExecutionService

    class Stat:
        estop = False
        task_state = MachineState.ON.value
        task_mode = MachineMode.MDI
        echo_serial_number = 7
        interp_state = 1  # idle all along (the race)

        def __init__(self):
            self.polls = 0

        def poll(self):
            self.polls += 1
            busy = self.polls < 5
            self.state = RcsStatus.EXEC if busy else RcsStatus.DONE
            self.queue = 1 if busy else 0

    stat = Stat()
    import services.program.MacroExecutionService as exec_module
    old = exec_module._IDLE_POLL_S
    exec_module._IDLE_POLL_S = 0
    try:
        assert MacroExecutionService._wait_until_idle(stat, 7) is None
    finally:
        exec_module._IDLE_POLL_S = old
    assert stat.polls >= 5


def test_xy_homing_runs_the_command_after_it_and_leaves_z_alone(machine):
    service, ran = machine.service(), []
    assert service.xy_homed() is False
    service.start_xy(lambda: ran.append(service.xy_homed()))
    service.join(timeout=5)
    assert ran == [True]
    assert machine.stat.homed == [1, 1, 1, 0]


def test_nothing_runs_after_a_homing_that_failed(machine):
    machine.unhomeable.add(0)
    service, ran = machine.service(), []
    service.start_xy(lambda: ran.append(True))
    service.join(timeout=5)
    assert ran == []
