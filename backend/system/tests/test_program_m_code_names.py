"""nc_files/ is LinuxCNC's first place to look for a subroutine: a program
there must not have the name of an M-code's file."""
from __future__ import annotations

import io

import pytest
from domain_file_services import ProgramFileService


@pytest.fixture()
def programs(tmp_path) -> ProgramFileService:
    return ProgramFileService(tmp_path)


@pytest.mark.parametrize("name", ["ams_load.ngc", "ams_load.gcode", "on_abort.ngc", "g28.gcode"])
def test_an_m_code_name_is_refused(programs, tmp_path, name):
    (tmp_path / "part.ngc").write_text("M2\n")
    for store in (
        lambda: programs.save_upload_stream(name, io.BytesIO(b"M2\n")),
        lambda: programs.write_file(name, "M2\n"),
        lambda: programs.rename("part.ngc", name),
        lambda: programs.copy("part.ngc", name),
    ):
        with pytest.raises(ValueError, match="name of an M-code"):
            store()
    assert [p.name for p in tmp_path.iterdir()] == ["part.ngc"]


def test_in_a_folder_it_is_allowed(programs, tmp_path):
    (tmp_path / "job").mkdir()
    programs.write_file("job/ams_load.ngc", "M2\n")
    assert (tmp_path / "job" / "ams_load.ngc").exists()
