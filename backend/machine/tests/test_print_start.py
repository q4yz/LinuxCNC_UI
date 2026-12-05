"""A converted print's G28 / G29 (``; LINUXCNC_UI_PRESTART:``) run before
the program starts (`PrintStartService`), and MDI ``G28`` / ``G29``."""
from __future__ import annotations

import pytest

import services.program.PrintStartService as module
from core.gcode_converter import convert


class Recorder:
    def __init__(self):
        self.calls: list = []


@pytest.fixture
def rig(monkeypatch, tmp_path):
    rec = Recorder()
    events: list = []

    class Homing:
        def is_running(self): return False
        def run_blocking(self, stat):
            rec.calls.append("home")
            return rec.home_reason if hasattr(rec, "home_reason") else None
        def require_homed(self): rec.calls.append("guard")

    class ZTilt:
        configured = True
        def settings(self): return {} if self.configured else None
        def run(self, stat): rec.calls.append("z_tilt")

    homing, z_tilt = Homing(), ZTilt()
    import services.motion.HomingRoutineService as homing_module
    import services.motion.LevelingService as leveling
    monkeypatch.setattr(homing_module, "get_homing_routine_service", lambda: homing)

    def level(stat, **kw):
        if kw:
            rec.calls.append(("level", kw))
            return None
        if not z_tilt.configured:
            events.append("G29 skipped: this machine has no [z_tilt] and no [bed_mesh].")
            return None
        rec.calls.append("z_tilt")
        return None

    monkeypatch.setattr(leveling, "level", level)
    monkeypatch.setattr(module, "get_stat_channel", lambda: object())
    monkeypatch.setattr(module, "execute_sync_cmd", lambda name, timeout=0, *a: rec.calls.append((name, *a)))
    class Console:
        def log_event(self, message, level=None, source=None): events.append(message)

    monkeypatch.setattr(module, "get_console_logger", lambda: Console())
    rec.events, rec.z_tilt = events, z_tilt
    return rec


def _start(steps):
    service = module.PrintStartService()
    service.start(steps)
    service.join(5)


def test_home_level_then_run(rig):
    _start(["home", "level"])
    assert rig.calls[:3] == ["home", "z_tilt", "guard"]
    assert rig.calls[3][0] == "mode" and rig.calls[4][0] == "auto"


def test_level_without_z_tilt_is_skipped(rig):
    rig.z_tilt.configured = False
    _start(["home", "level"])
    assert "z_tilt" not in rig.calls and any(c[0] == "auto" for c in rig.calls if isinstance(c, tuple))
    assert any("no [z_tilt]" in e for e in rig.events)


def test_klipper_probing_from_the_file(rig):
    """Z_TILT_ADJUST / BED_MESH_CALIBRATE ADAPTIVE=1 in the start G-code."""
    _start(["home", "tilt", "adaptive_mesh"])
    assert rig.calls[:3] == ["home", ("level", {"mesh_too": False, "what": "Z_TILT_ADJUST"}),
                             ("level", {"tilt": False, "adaptive": True, "what": "BED_MESH_CALIBRATE"})]
    assert any(isinstance(c, tuple) and c[0] == "auto" for c in rig.calls)


def test_g29_already_meshed(rig):
    _start(["tilt", "level", "mesh"])
    assert rig.calls[0] == "z_tilt" and not any(isinstance(c, tuple) and c[0] == "level" for c in rig.calls)


def test_failed_homing_does_not_start_the_program(rig):
    rig.home_reason = "joint 0 did not home"
    _start(["home"])
    assert not any(isinstance(c, tuple) and c[0] == "auto" for c in rig.calls)
    assert rig.events[-1].startswith("Print not started: homing")


def test_prestart_steps_read_from_the_file(tmp_path):
    path = tmp_path / "print.ngc"
    path.write_text(convert("G28\nG29\nG1 X1 Y1 E1\n").text)
    assert module.prestart_steps(str(path)) == ["home", "level"]
    plain = tmp_path / "part.ngc"
    plain.write_text("G0 X1\nM2\n")
    assert module.prestart_steps(str(plain)) == []
    assert module.prestart_steps(str(tmp_path / "missing.ngc")) == []


def test_mdi_g28_runs_the_homing(monkeypatch):
    import services.motion.HomingRoutineService as homing_module
    from services.machine.StateService import StateService

    started = []

    class Homing:
        def __init__(self, override): self._override = override
        def override(self): return self._override
        def applies_to(self, axis): return self._override is not None and axis in "xyz"
        def is_running(self): return False
        def start(self, steps=None): started.append(None if steps is None else [s.axes for s in steps])

    monkeypatch.setattr(homing_module, "get_homing_routine_service", lambda: Homing({"gcode": "G28"}))
    assert StateService._ui_command("G28") and StateService._ui_command("g28 z")
    assert started == [None, None]  # the routine
    monkeypatch.setattr(homing_module, "get_homing_routine_service", lambda: Homing(None))
    assert StateService._ui_command("G28 X")
    assert started[-1] == [("X",)]  # no routine: home X directly
    assert not StateService._ui_command("G28.1") and not StateService._ui_command("G0 X1")


def test_the_bed_heats_before_probing(rig, monkeypatch):
    """``bed=60``: the start G-code's bed temperature, reached before the
    mesh (a mesh of the hot bed)."""
    monkeypatch.setattr(module, "heat_bed", lambda stat, t: rig.calls.append(("bed", t)))
    _start(["home", "adaptive_mesh", "bed=60"])
    assert rig.calls[:3] == ["home", ("bed", 60.0),
                             ("level", {"tilt": False, "adaptive": True, "what": "BED_MESH_CALIBRATE"})]
    rig.calls.clear()
    _start(["home", "bed=60"])  # nothing probed: the program heats
    assert ("bed", 60.0) not in rig.calls


def test_heat_bed_waits_and_gives_up():
    class Stat:
        estop = False
        def poll(self): pass

    temps, targets, now = iter([20.0, 40.0, 58.5]), [], [0.0]
    sleep = lambda s: now.__setitem__(0, now[0] + s)  # noqa: E731
    stat = Stat()
    assert module.heat_bed(stat, 60, read=lambda: next(temps), set_target=targets.append,
                           clock=lambda: now[0], sleep=sleep) is None
    assert targets == [60] and now[0] == 2.0
    reason = module.heat_bed(stat, 60, read=lambda: 30.0, set_target=targets.append,
                             clock=lambda: now[0], sleep=sleep, timeout=5)
    assert "did not reach 60" in reason
    stat.estop = True
    assert module.heat_bed(stat, 60, read=lambda: 30.0, set_target=targets.append,
                           clock=lambda: now[0], sleep=sleep) == "E-stop"
    assert module.heat_bed(stat, 60, read=lambda: None, set_target=targets.append) is None


def test_the_bed_temperature_before_probing_is_in_the_header():
    text = convert("M140 S55\nG28\nM190 S60\nBED_MESH_CALIBRATE ADAPTIVE=1\nG1 X1 Y1 E1 F600\nM140 S70\n").text
    assert text.splitlines()[0] == "; LINUXCNC_UI_PRESTART: home adaptive_mesh bed=60"
    assert convert("M190 S60\nG28\nG1 X1 Y1 E1\n").text.splitlines()[0] == "; LINUXCNC_UI_PRESTART: home"
