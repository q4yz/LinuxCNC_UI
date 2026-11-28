"""EmptyProgram.ngc (the unload workaround) reads as "no file loaded"."""
from __future__ import annotations

from types import SimpleNamespace

from domain_file_services import ProgramFileService, paths
from services.program.loaded_program import is_empty_program, loaded_file


def test_the_empty_program_is_no_file():
    empty = str(paths.NC_FILES_DIR / ProgramFileService.EMPTY_PROGRAM)
    assert is_empty_program(empty)
    assert loaded_file(SimpleNamespace(file=empty)) == ""
    assert loaded_file(SimpleNamespace(file="")) == ""
    assert loaded_file(None) == ""
    real = str(paths.NC_FILES_DIR / "benchy.ngc")
    assert loaded_file(SimpleNamespace(file=real)) == real
    # a user's file of that name somewhere else is a real program
    other = str(paths.NC_FILES_DIR / "parts" / ProgramFileService.EMPTY_PROGRAM)
    assert loaded_file(SimpleNamespace(file=other)) == other


def test_state_progress_and_start_guard_treat_it_as_idle(monkeypatch):
    import services.machine.StateService as state_mod
    import services.program.ProgramService as program_mod
    from hardware import linuxcnc
    from dtos.state.MachineStateDto import MachineState

    stat = SimpleNamespace(
        file=str(paths.NC_FILES_DIR / ProgramFileService.EMPTY_PROGRAM),
        task_state=getattr(linuxcnc, "STATE_ON", 4), estop=0,
        interp_state=getattr(linuxcnc, "INTERP_IDLE", 1),
        current_line=0, motion_line=0, homed=[1, 1, 1], poll=lambda: None,
    )
    monkeypatch.setattr(state_mod, "get_stat_channel", lambda: stat)
    monkeypatch.setattr(program_mod, "get_stat_channel", lambda: stat)
    service = state_mod.StateService()
    assert service.get_state() == MachineState.IDLE
    assert service.get_state_snapshot().file == ""
    program = program_mod.ProgramService()
    assert program.progress_program().file == ""
    assert program._is_program_loaded() is False
