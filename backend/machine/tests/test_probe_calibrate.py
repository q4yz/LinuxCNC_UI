"""``PROBE_CALIBRATE`` / ``TESTZ`` / ``ACCEPT`` / ``ABORT`` (the paper test for
``[probe] z_offset``) and the probe offsets in ``probe_points``."""
from __future__ import annotations

import pytest

import services.calibration.ProbeCalibrateService as module
import services.motion.Probing as probing
from exceptions import BadRequestError
from hardware.Connection import MachineState

TRIGGER_Z = 2.0


class Config:
    def __init__(self, probe=None):
        self.payload = {
            "probe": probe if probe is not None else {"pin": "PB6", "x_offset": -25.0, "y_offset": 10.0,
                                                      "second_speed": 0},
            "axes": [{"id": "z", "joint_numbers": [2], "position_min": -2.0}],
        }

    def load_payload(self):
        return self.payload

    def get_axes(self):
        return self.payload["axes"]


class Stat:
    def __init__(self):
        self.estop = False
        self.task_state = MachineState.ON.value
        self.homed = [1, 1, 1]
        self.position = [100.0, 100.0, 10.0, 0.0]
        self.actual_position = list(self.position)
        self.probed_position = [0.0, 0.0, 0.0, 0.0]
        self.probe_tripped = False
        self.interp_state = 1

    def poll(self):
        pass


@pytest.fixture
def rig(monkeypatch):
    stat = Stat()
    lines, events = [], []
    relative = {"on": False}

    def dispatch(line, ack_timeout=1.0):
        lines.append(line)
        if line == "G91":
            relative["on"] = True
        elif line == "G90":
            relative["on"] = False
        elif line.startswith("G38.2"):
            stat.probed_position = [stat.position[0], stat.position[1], TRIGGER_Z, 0.0]
            stat.position[2] = TRIGGER_Z
            stat.probe_tripped = True
        elif line.startswith("G53 G1 "):
            for word in line.split()[2:]:
                if word[0] in "XY":
                    stat.position["XY".index(word[0])] = float(word[1:])
        elif line.startswith("G53 G0 Z"):
            stat.position[2] = float(line.split("Z")[1])
        elif line.startswith("G0 ") and relative["on"]:
            for word in line.split()[1:]:
                stat.position["XYZ".index(word[0])] += float(word[1:])
        return None

    monkeypatch.setattr(probing, "dispatch_mdi", dispatch)
    monkeypatch.setattr(probing.MacroExecutionService, "_wait_until_idle", staticmethod(lambda stat, serial: None))

    class Console:
        def log_event(self, message, level=None, source=None):
            events.append((str(getattr(level, "value", level)), message))

    monkeypatch.setattr(module, "get_console_logger", lambda: Console())
    return type("R", (), {"stat": stat, "lines": lines, "events": events})


def test_start_puts_the_nozzle_over_the_probed_spot_at_the_trigger_height(rig):
    service = module.ProbeCalibrateService(Config())
    session = service.start(rig.stat)
    assert session.trigger_z == TRIGGER_Z
    # up from the trigger height (absolute: the machine stopped below it), over the spot, down to it
    assert rig.lines == ["G91", "G38.2 Z-11.9900 F300.0", "G90", "G53 G0 Z7.0000", "G91", "G0 X-25.0000 Y10.0000",
                         "G90", "G53 G0 Z2.0000", "G90"]
    # the nozzle moved by the probe's offset: it is where the probe touched
    assert rig.stat.position[:3] == [75.0, 110.0, TRIGGER_Z]
    assert rig.events[-1][0] == "INFO" and "ACCEPT" in rig.events[-1][1]


def test_testz_and_accept_give_the_z_offset(rig):
    service = module.ProbeCalibrateService(Config())
    service.start(rig.stat)
    assert service.testz(rig.stat, -1.5) == pytest.approx(1.5)
    assert service.testz(rig.stat, -0.25) == pytest.approx(1.75)
    assert service.testz(rig.stat, 0.05) == pytest.approx(1.70)
    assert "z_offset 1.7000" in rig.events[-1][1]
    assert service.accept(rig.stat) == pytest.approx(1.70)
    level, text = rig.events[-1]
    assert level == "INFO" and "z_offset: 1.700" in text and "calibration.ini" in text
    assert service.session is None and service.last_z_offset == pytest.approx(1.70)
    import services.calibration.CalibrationService as calibration

    store = calibration.calibration_file()
    assert store.number("PROBE_Z_OFFSET") == pytest.approx(1.70)
    assert store.state("probe_z_offset")["result"] == "z_offset 1.700 mm"


def test_accept_refuses_a_nozzle_above_the_trigger_height(rig):
    service = module.ProbeCalibrateService(Config())
    service.start(rig.stat)
    service.testz(rig.stat, 0.5)
    assert service.accept(rig.stat) == pytest.approx(-0.5)
    assert rig.events[-1][0] == "ERROR"


def test_commands_without_a_session(rig, monkeypatch):
    monkeypatch.setattr(module, "get_stat_channel", lambda: rig.stat)
    service = module.ProbeCalibrateService(Config())
    with pytest.raises(BadRequestError):
        service.run_command("ACCEPT")
    with pytest.raises(BadRequestError):
        service.run_command("TESTZ Z=-0.1")
    assert service.run_command("ABORT") is False  # nothing of ours to abort
    assert service.run_command("G0 X1") is False


def test_testz_needs_a_sensible_step(rig, monkeypatch):
    monkeypatch.setattr(module, "get_stat_channel", lambda: rig.stat)
    service = module.ProbeCalibrateService(Config())
    service.start(rig.stat)
    for bad in ("TESTZ", "TESTZ Z=abc", "TESTZ Z=0", "TESTZ Z=-6"):
        with pytest.raises(BadRequestError):
            service.run_command(bad)
    assert service.run_command("abort")
    assert service.session is None


def test_mdi_runs_the_whole_test(rig, monkeypatch):
    monkeypatch.setattr(module, "get_stat_channel", lambda: rig.stat)
    service = module.ProbeCalibrateService(Config())
    assert service.run_command("PROBE_CALIBRATE SPEED=2")
    service.join(5)
    assert "G38.2 Z-11.9900 F120.0" in rig.lines
    assert service.run_command("TESTZ Z=-1.2")
    service.join(5)
    assert service.run_command("ACCEPT")
    assert service.last_z_offset == pytest.approx(1.2)


def test_needs_a_probe(rig):
    config = Config()
    config.payload["probe"] = None
    with pytest.raises(BadRequestError):
        module.ProbeCalibrateService(config).start(rig.stat)


def test_probe_points_moves_the_nozzle_by_the_offsets_and_subtracts_z_offset(rig):
    heights = probing.probe_points(
        rig.stat, [(50.0, 60.0)], safe_z=5.0, travel_mm_s=50.0, probe_mm_s=5.0, bottom=-2.0,
        offsets=probing.ProbeOffsets(-25.0, 10.0, 0.5),
    )
    assert "G53 G1 X75.0000 Y50.0000 F3000.0" in rig.lines  # the probe lands on X50 Y60
    assert heights == [pytest.approx(TRIGGER_Z - 0.5)]


def test_probe_offsets_from_payload():
    assert probing.ProbeOffsets.from_payload({}) == probing.ProbeOffsets()
    assert probing.ProbeOffsets.from_payload({"probe": {"x_offset": 1, "z_offset": 2.5}}) == \
        probing.ProbeOffsets(1.0, 0.0, 2.5)


def test_snapshot_for_the_card_while_the_paper_test_waits(rig, monkeypatch):
    """The Calibration tab's paper test: the session is open but nothing
    moves — its buttons (TESTZ, ACCEPT) must stay usable, and it shows the
    z_offset ACCEPT would save."""
    service = module.ProbeCalibrateService(Config())
    monkeypatch.setattr(module, "get_stat_channel", lambda: rig.stat)
    assert service.snapshot() == {"session": False, "moving": False}
    service.start(rig.stat)
    service.testz(rig.stat, -1.5)
    snap = service.snapshot()
    assert snap["session"] is True and snap["moving"] is False
    assert snap["trigger_z"] == TRIGGER_Z and snap["nozzle_z"] == pytest.approx(0.5)
    assert snap["offset_now"] == pytest.approx(1.5)
    assert (snap["x_offset"], snap["y_offset"]) == (-25.0, 10.0)


def test_the_calibration_item_is_not_running_while_the_paper_test_waits():
    """It was ``running`` for the whole session, which disabled the card's
    TESTZ and Accept buttons: the paper test could not move down or save."""
    import inspect

    import services.calibration.CalibrationService as calibration

    source = inspect.getsource(calibration)
    assert "running=calibrate.is_running," in source
    assert "**calibrate.snapshot()" in source


def test_standalone_probe_calibrate_never_invents_a_temp_curve(rig, monkeypatch):
    """Two normal PROBE_CALIBRATE runs at different bed temps (e.g. 50.5 °C -> 3.60,
    then 31.0 °C -> 3.24) must NOT silently build a bogus +0.36 mm temp curve."""
    import services.calibration.CalibrationService as calibration

    service = module.ProbeCalibrateService(Config())
    for temp, offset in ((50.5, 3.60), (31.0, 3.24)):
        monkeypatch.setattr(probing, "bed_temperature", lambda payload, t=temp: t)
        service.start(rig.stat)
        service.testz(rig.stat, -offset)
        service.accept(rig.stat)
    store = calibration.calibration_file()
    assert store.number("PROBE_Z_OFFSET") == pytest.approx(3.24)
    assert "PROBE_Z_OFFSET_TEMPS" not in store.values()


def test_accept_at_bed_temperatures_builds_the_curve(rig, monkeypatch):
    import services.calibration.CalibrationService as calibration

    # Guided Probe temperature curve wizard active -> records points into PROBE_Z_OFFSET_TEMPS
    monkeypatch.setattr(calibration, "_curve_active", lambda: True)
    service = module.ProbeCalibrateService(Config())
    for temp, offset in ((22.0, 1.70), (45.0, 1.74), (55.0, 1.76)):
        monkeypatch.setattr(probing, "bed_temperature", lambda payload, t=temp: t)
        service.start(rig.stat)
        service.testz(rig.stat, -offset)
        service.accept(rig.stat)
    store = calibration.calibration_file()
    # Curve is stored as relative offsets zeroed at the last PROBE_Z_OFFSET temp (55 °C)
    assert store.values()["PROBE_Z_OFFSET_TEMPS"] == "22.0:-0.0600 45.0:-0.0200 55.0:0.0000"
    assert store.number("PROBE_Z_OFFSET") == pytest.approx(1.76)
    assert "at bed 55 °C; curve: parabola through 3 points" in store.state("probe_z_offset")["result"]
    assert any("probe temperature curve" in text for _, text in rig.events)

    # Nozzle change (normal PROBE_CALIBRATE, wizard NOT active): a single PROBE_CALIBRATE at 22 °C
    # with z_offset=2.90 keeps the curve shape and re-zeros it at 22 °C
    monkeypatch.setattr(calibration, "_curve_active", lambda: False)
    monkeypatch.setattr(probing, "bed_temperature", lambda payload: 22.0)
    service.start(rig.stat)
    service.testz(rig.stat, -2.90)
    service.accept(rig.stat)
    assert store.number("PROBE_Z_OFFSET") == pytest.approx(2.90)
    assert store.values()["PROBE_Z_OFFSET_TEMPS"] == "22.0:0.0000 45.0:0.0400 55.0:0.0600"
    payload = {"probe": {"z_offset": 2.90, "z_offset_temps": [[22.0, 0.0], [45.0, 0.04], [55.0, 0.06]]}}
    assert probing.ProbeOffsets.at_bed_temperature(payload, 22.0).z == pytest.approx(2.90)
    assert probing.ProbeOffsets.at_bed_temperature(payload, 45.0).z == pytest.approx(2.94)
    assert probing.ProbeOffsets.at_bed_temperature(payload, 55.0).z == pytest.approx(2.96)


def test_probing_takes_the_z_offset_of_the_bed_temperature():
    payload = {"probe": {"x_offset": 1.0, "y_offset": 2.0, "z_offset": 1.7,
                         "z_offset_temps": [[20.0, 0.0], [60.0, 0.08]]}}
    logged = []
    offsets = probing.ProbeOffsets.at_bed_temperature(payload, 40.0, log=lambda text, warn: logged.append((text, warn)))
    assert (offsets.x, offsets.y) == (1.0, 2.0) and offsets.z == pytest.approx(1.74)
    assert logged == [("probe z_offset 1.740 mm (base 1.700, temp +0.040 at bed 40.0 °C).", False)]
    hot = probing.ProbeOffsets.at_bed_temperature(payload, 100.0, log=lambda text, warn: logged.append((text, warn)))
    assert hot.z == pytest.approx(1.86)
    assert logged[-1][1] is True and "extrapolated 40 °C" in logged[-1][0]
    # legacy absolute z_offset_temps still works seamlessly
    legacy = {"probe": {"z_offset": 1.7, "z_offset_temps": [[20.0, 1.70], [60.0, 1.78]]}}
    assert probing.ProbeOffsets.at_bed_temperature(legacy, 40.0).z == pytest.approx(1.74)
    # no curve / no reading: the plain z_offset
    assert probing.ProbeOffsets.at_bed_temperature({"probe": {"z_offset": 1.7}}, 40.0).z == 1.7


def test_bed_temperature_reads_the_beds_sensor(monkeypatch):
    import hardware.Connection as connection

    monkeypatch.setattr(connection, "read_hal_pin", lambda name: 48.5 if name == "thb-PV" else None)
    payload = {"tools": [{"id": "e0", "type": "extruder", "sensor": "th0"},
                         {"id": "bed", "type": "heated_bed", "sensor": "thb"}]}
    assert probing.bed_temperature(payload) == 48.5
    assert probing.bed_temperature({"tools": []}) is None


def test_probe_calibrate_resets_live_z_offset_and_updates_active_mesh(rig, monkeypatch, tmp_path):
    from core.bed_mesh_file import write_mesh
    from domain_file_services import paths
    import services.motion.BedMeshProbeService as mesh_probe
    import services.motion.BedMeshService as mesh_svc
    import services.program.PrintTuningService as tuning_mod

    tuning = tuning_mod.PrintTuningService()
    tuning.set_z_offset(-0.8)  # stale tuned live Z offset before calibration
    monkeypatch.setattr(tuning_mod, "get_print_tuning_service", lambda: tuning)

    class Comp:
        def __init__(self):
            self.on = True
            self.history = []

        def is_enabled(self):
            return self.on

        def set_enabled(self, on):
            self.on = on
            self.history.append(on)
            return on

    comp = Comp()
    monkeypatch.setattr(mesh_svc, "get_bed_mesh_service", lambda: comp)
    monkeypatch.setattr(mesh_probe.BedMeshProbeService, "_wait_offset_zero", staticmethod(lambda: None))
    monkeypatch.setattr(paths, "BED_MESHES_DIR", tmp_path / "bed_meshes")
    monkeypatch.setattr(paths, "ACTIVE_BED_MESH_FILE", tmp_path / "bed_mesh_active.txt")
    # Mesh probed with old z_offset=0.5 (bed at 0.00 in old coords)
    write_mesh("default", [0.0, 100.0], [0.0, 100.0], [[0.0, 0.05], [-0.05, 0.0]],
               paths.BED_MESHES_DIR, paths.ACTIVE_BED_MESH_FILE)

    config = Config({"pin": "PB6", "x_offset": 0.0, "y_offset": 0.0, "z_offset": 0.5, "second_speed": 0})
    config.payload["bed_mesh"] = {"mesh_min": [0, 0], "mesh_max": [100, 100]}
    service = module.ProbeCalibrateService(config)

    service.start(rig.stat)
    assert tuning.z_offset == 0.0  # live Z reset before probing
    assert comp.on is False  # mesh switched off for paper test
    assert any("live Z offset (-0.800 mm) reset to 0" in msg for _, msg in rig.events)

    service.testz(rig.stat, -1.7)
    assert service.accept(rig.stat) == pytest.approx(1.7)
    assert tuning.z_offset == 0.0
    assert comp.on is True  # re-enabled after ACCEPT
    # Active mesh shifted by old_z_offset (0.5) - new_z_offset (1.7) = -1.2 mm
    lines = paths.ACTIVE_BED_MESH_FILE.read_text().splitlines()
    assert lines[1] == "0 0 -1.2000"
    assert lines[2] == "100 0 -1.1500"


def test_probe_calibrate_abort_restores_bed_mesh(rig, monkeypatch):
    import services.motion.BedMeshProbeService as mesh_probe
    import services.motion.BedMeshService as mesh_svc

    class Comp:
        on = True

        def is_enabled(self):
            return self.on

        def set_enabled(self, on):
            self.on = on
            return on

    comp = Comp()
    monkeypatch.setattr(mesh_svc, "get_bed_mesh_service", lambda: comp)
    monkeypatch.setattr(mesh_probe.BedMeshProbeService, "_wait_offset_zero", staticmethod(lambda: None))
    config = Config()
    config.payload["bed_mesh"] = {"mesh_min": [0, 0], "mesh_max": [100, 100]}
    service = module.ProbeCalibrateService(config)
    service.start(rig.stat)
    assert comp.on is False
    service.abort()
    assert comp.on is True


def test_probe_calibrate_clears_stale_work_z_offsets(rig):
    rig.stat.g5x_offset = [0.0, 0.0, -0.3, 0.0]
    rig.stat.g92_offset = [0.0, 0.0, 0.05, 0.0]
    service = module.ProbeCalibrateService(Config())
    service.start(rig.stat)
    assert "G10 L2 P0 Z0" in rig.lines
    assert "G92.1" in rig.lines
    assert any("cleared Z work offset" in msg for lvl, msg in rig.events if lvl == "WARNING")
    assert any("cleared G92 Z offset" in msg for lvl, msg in rig.events if lvl == "WARNING")
