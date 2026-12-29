"""scripts/move_m_code_edits.sh: an operator's M-codes end up in
machine_config/m_codes/user before an update touches the defaults."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from domain_file_services.paths import PROJECT_ROOT

OLD_STUB = "import os\nimport sys\n\nsys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))\nimport ui_backend\n"
INI = (
    "[RS274NGC]\nUSER_M_PATH = /home/me/ui/machine_config/m_codes\n"
    "SUBROUTINE_PATH = /home/me/ui/macros:/home/me/ui/machine_config/m_codes:subroutines\n"
)


def _git(repo: Path, *args: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    return subprocess.run(["git", *identity, *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture()
def codes(tmp_path: Path) -> Path:
    codes = tmp_path / "machine_config" / "m_codes"
    (codes / "user").mkdir(parents=True)
    (codes / "user" / ".gitignore").write_text("*\n!.gitignore\n")
    (codes / "ams_unload.ngc").write_text("default\n")
    (codes / "m600.ngc").write_text("default\n")
    (codes / "M104").write_text(OLD_STUB)
    (tmp_path / "scripts").mkdir()
    shutil.copy(PROJECT_ROOT / "scripts" / "move_m_code_edits.sh", tmp_path / "scripts")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "defaults")
    return codes


def _move(codes: Path) -> str:
    script = codes.parents[1] / "scripts" / "move_m_code_edits.sh"
    return subprocess.run(["bash", str(script)], check=True, capture_output=True, text=True, timeout=30).stdout


def test_edited_and_added_files_move_and_the_defaults_come_back(codes):
    (codes / "ams_unload.ngc").write_text("mine\n")
    (codes / "M101").write_text(OLD_STUB)
    (codes / "M101").chmod(0o755)
    (codes / "M104").chmod(0o755)  # only the mode: not an edit
    out = _move(codes)
    assert (codes / "user" / "ams_unload.ngc").read_text() == "mine\n"
    assert (codes / "ams_unload.ngc").read_text() == "default\n"
    own = codes / "user" / "M101"
    assert not (codes / "M101").exists() and own.stat().st_mode & 0o111
    assert "sys.path[:0] = [_here, os.path.dirname(_here)]" in own.read_text()  # finds ui_backend.py one folder up
    assert sorted(p.name for p in (codes / "user").iterdir()) == [".gitignore", "M101", "ams_unload.ngc"]
    assert "ams_unload.ngc" in out and _move(codes) == ""


def test_an_own_file_is_never_overwritten(codes):
    (codes / "user" / "ams_unload.ngc").write_text("mine\n")
    for edit in ("edit 1\n", "edit 2\n"):
        (codes / "ams_unload.ngc").write_text(edit)
        _move(codes)
    assert (codes / "user" / "ams_unload.ngc").read_text() == "mine\n"
    olds = {p.read_text() for p in (codes / "user").glob("ams_unload.ngc.old*")}
    assert olds == {"edit 1\n", "edit 2\n"}


def test_an_existing_ini_looks_in_the_own_folder_first(codes):
    ini = codes.parent / "machines" / "m" / "configs" / "machine.ini"
    ini.parent.mkdir(parents=True)
    ini.write_text(INI)
    _move(codes)
    _move(codes)
    m_codes = "/home/me/ui/machine_config/m_codes"
    assert ini.read_text().splitlines()[1:] == [
        f"USER_M_PATH = {m_codes}/user:{m_codes}",
        f"SUBROUTINE_PATH = {m_codes}/user:/home/me/ui/macros:{m_codes}:subroutines",
    ]
