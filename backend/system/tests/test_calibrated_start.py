"""Machine start: calibration.ini merged into machine.calibrated.ini."""
from __future__ import annotations

import json

from services.MachineLifecycleService import MachineLifecycleService


def test_starts_the_calibrated_ini(tmp_path):
    ini = tmp_path / "machine.ini"
    ini.write_text("[HEATER_BED]\nPID_KP = 10\n")
    (tmp_path / "hardware.json").write_text(json.dumps({}))
    assert MachineLifecycleService._calibrated(ini) == ini
    (tmp_path / "calibration.ini").write_text("[HEATER_BED]\nPID_KP = 22\n")
    path = MachineLifecycleService._calibrated(ini)
    assert path.name == "machine.calibrated.ini" and "PID_KP = 22" in path.read_text()


def test_a_broken_calibration_file_never_stops_the_machine(tmp_path):
    ini = tmp_path / "machine.ini"
    ini.write_text("[HEATER_BED]\nPID_KP = 10\n")
    (tmp_path / "calibration.ini").write_bytes(b"\xff\xfe garbage [[[")
    assert MachineLifecycleService._calibrated(ini) == ini


def test_start_puts_the_stallguard_threshold_into_the_board(tmp_path):
    from core.calibration_file import CalibrationFile

    ini = tmp_path / "machine.ini"
    ini.write_text("[EMC]\nMACHINE = m\n")
    board = {"Modules": [{"Type": "TMC2209", "Comment": "stepper_x TMC driver", "Stall sensitivity": 100,
                          "Stealth chop": "on"}]}
    (tmp_path / "config_mcu.txt").write_text(json.dumps(board, indent=2))
    (tmp_path / "calibration.ini").write_text("[CALIBRATION]\nSTALL_STEPPER_X = 70\n")
    assert MachineLifecycleService._calibrated(ini) == ini  # no INI keys
    assert json.loads((tmp_path / "config_mcu.txt").read_text())["Modules"][0]["Stall sensitivity"] == 70
    assert CalibrationFile(tmp_path / "calibration.ini").state("sensorless_stepper_x") == {"loaded": "70"}


def test_restart_shifts_active_bed_mesh_when_probe_z_offset_moves_home_offset(tmp_path, monkeypatch):
    from core.bed_mesh_file import write_mesh
    from domain_file_services import paths

    monkeypatch.setattr(paths, "BED_MESHES_DIR", tmp_path / "bed_meshes")
    monkeypatch.setattr(paths, "ACTIVE_BED_MESH_FILE", tmp_path / "bed_mesh_active.txt")
    # Before restart: HOME_OFFSET was 0.5, user calibrated z_offset=1.7, so active mesh has -1.2 mm
    write_mesh("default", [0.0, 100.0], [0.0, 100.0], [[-1.2, -1.15], [-1.25, -1.2]],
               paths.BED_MESHES_DIR, paths.ACTIVE_BED_MESH_FILE)

    ini = tmp_path / "machine.ini"
    ini.write_text("[JOINT_2]\nHOME_OFFSET = 0.5\nHOME = 5.5\n")
    payload = {
        "probe": {"pin": "PB6", "z_offset": 0.5},
        "z_virtual_endstop": {"speed": 5.0},
        "bed_mesh": {"mesh_min": [0, 0], "mesh_max": [100, 100], "zero_reference_position": None},
        "axes": [{"id": "z", "joint_numbers": [2]}],
    }
    (tmp_path / "hardware.json").write_text(json.dumps(payload))
    (tmp_path / "calibration.ini").write_text("[CALIBRATION]\nPROBE_Z_OFFSET = 1.7\n")

    path = MachineLifecycleService._calibrated(ini)
    assert "HOME_OFFSET = 1.7" in path.read_text()
    # Active mesh shifted by +1.2 mm back to ~0.0 so the offset is not double-applied after restart
    lines = paths.ACTIVE_BED_MESH_FILE.read_text().splitlines()
    assert lines[1] == "0 0 0.0000"
    assert lines[2] == "100 0 0.0500"

    # Second restart with the same calibration.ini: HOME_OFFSET unchanged -> no further shift
    MachineLifecycleService._calibrated(ini)
    assert paths.ACTIVE_BED_MESH_FILE.read_text().splitlines()[1] == "0 0 0.0000"
