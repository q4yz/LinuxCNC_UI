"""scripts/keep_m_code_edits.sh: an operator's edit in machine_config/m_codes
survives an update, or stops it before anything changes."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from domain_file_services.paths import PROJECT_ROOT

HELPER = PROJECT_ROOT / "scripts" / "keep_m_code_edits.sh"
UNLOAD = "; head\no<a> sub\nM66 E0 L0\nG4 P1\nM187 P-2\no<a> endsub\nM2\n"
MY_LINE = "o<io_move_start> call [10] [500] [60] [0]\n"
MINE = UNLOAD.replace("G4 P1\n", f"G4 P1\n{MY_LINE}")


def _git(repo: Path, *args: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    return subprocess.run(["git", *identity, *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def _update(repo: Path, tmp_path: Path, move: str = "git checkout -q --detach new") -> subprocess.CompletedProcess[str]:
    """What update.sh does around its git step."""
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    script = (
        f'set -e\n. "{HELPER}"\ntrap \'restore_m_code_edits; echo "MSG:$FAIL_MESSAGE"\' EXIT\n'
        f'set_aside_m_code_edits new "{work}"\n{move}\napply_m_code_edits\n'
    )
    return subprocess.run(["bash", "-c", script], cwd=repo, capture_output=True, text=True, timeout=30)


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    """HEAD at the old version; ``new`` changes the first line of ams_unload.ngc."""
    root = tmp_path / "repo"
    codes = root / "machine_config" / "m_codes"
    codes.mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    (codes / "ams_unload.ngc").write_text(UNLOAD)
    (codes / "m600.ngc").write_text("M2\n")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "old")
    _git(root, "checkout", "-qb", "new")
    (codes / "ams_unload.ngc").write_text(UNLOAD.replace("; head", "; new head"))
    _git(root, "commit", "-qam", "new")
    _git(root, "checkout", "-q", "main")
    return root


def test_an_edit_is_merged_into_the_new_version(repo, tmp_path):
    codes = repo / "machine_config" / "m_codes"
    (codes / "ams_unload.ngc").write_text(MINE)
    (codes / "m600.ngc").write_text("G4 P2\nM2\n")  # the update does not touch it
    result = _update(repo, tmp_path)
    assert result.returncode == 0, result.stderr
    assert _git(repo, "rev-parse", "HEAD") == _git(repo, "rev-parse", "new")
    assert (codes / "ams_unload.ngc").read_text() == MINE.replace("; head", "; new head")
    assert (codes / "m600.ngc").read_text() == "G4 P2\nM2\n"


def test_a_conflict_changes_nothing_and_names_the_file(repo, tmp_path):
    mine = MINE.replace("; head", "; my head")
    (repo / "machine_config" / "m_codes" / "ams_unload.ngc").write_text(mine)
    before = _git(repo, "rev-parse", "HEAD")
    result = _update(repo, tmp_path)
    assert result.returncode != 0 and "ams_unload.ngc" in result.stdout
    assert _git(repo, "rev-parse", "HEAD") == before
    assert (repo / "machine_config" / "m_codes" / "ams_unload.ngc").read_text() == mine


def test_a_failed_update_puts_the_edit_back(repo, tmp_path):
    (repo / "machine_config" / "m_codes" / "ams_unload.ngc").write_text(MINE)
    assert _update(repo, tmp_path, move="false").returncode != 0
    assert (repo / "machine_config" / "m_codes" / "ams_unload.ngc").read_text() == MINE


def test_without_edits_nothing_happens(repo, tmp_path):
    assert _update(repo, tmp_path).returncode == 0
    assert _git(repo, "status", "--porcelain") == ""
