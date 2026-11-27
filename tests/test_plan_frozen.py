"""The plan-frozen check, run against throwaway git repositories, and the shape of PLAN.md.

Every git call here relies on the autouse `isolate_from_git_hooks` fixture in conftest.py, which
drops `GIT_*` variables so a pre-push hook's `GIT_DIR` can't point these commands at this repo.
"""

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_plan_frozen.py"

PLAN = """# Plan

## Hypotheses

1. Something passes.

## Deviations

- None yet.
"""


def git(repo: Path, *args: str) -> None:
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "tag.gpgsign=false",
            *args,
        ],
        cwd=repo,
        check=True,
        capture_output=True,
    )


def check(repo: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    top = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    assert Path(top.stdout.strip()).resolve() == repo.resolve()
    (repo / "PLAN.md").write_text(PLAN)
    git(repo, "add", "PLAN.md")
    git(repo, "commit", "-q", "-m", "plan")
    return repo


def freeze(repo: Path) -> None:
    git(repo, "tag", "plan-frozen")


def test_passes_before_the_tag_exists(repo: Path) -> None:
    (repo / "PLAN.md").write_text(PLAN.replace("Something", "Anything"))
    result = check(repo)
    assert result.returncode == 0, result.stdout
    assert "not frozen" in result.stdout


def test_passes_when_unchanged(repo: Path) -> None:
    freeze(repo)
    assert check(repo).returncode == 0


def test_passes_when_only_deviations_change(repo: Path) -> None:
    freeze(repo)
    (repo / "PLAN.md").write_text(PLAN.replace("- None yet.", "- 2026-12-01: fewer cases."))
    assert check(repo).returncode == 0


def test_fails_when_a_line_above_deviations_changes(repo: Path) -> None:
    freeze(repo)
    (repo / "PLAN.md").write_text(PLAN.replace("Something passes", "Something else passes"))
    result = check(repo)
    assert result.returncode == 1
    assert "+1. Something else passes." in result.stdout


def test_fails_when_a_committed_change_is_checked_out(repo: Path) -> None:
    freeze(repo)
    (repo / "PLAN.md").write_text(PLAN.replace("# Plan", "# Plan, revised"))
    git(repo, "commit", "-q", "-am", "edit")
    assert check(repo).returncode == 1


def test_fails_when_the_deviations_heading_is_removed(repo: Path) -> None:
    freeze(repo)
    (repo / "PLAN.md").write_text(PLAN.replace("## Deviations\n", ""))
    assert check(repo).returncode == 1


def test_fails_when_plan_is_deleted(repo: Path) -> None:
    freeze(repo)
    (repo / "PLAN.md").unlink()
    assert check(repo).returncode == 1


def test_refuses_a_shallow_clone(repo: Path, tmp_path: Path) -> None:
    freeze(repo)
    (repo / "PLAN.md").write_text(PLAN.replace("- None yet.", "- A later note."))
    git(repo, "commit", "-q", "-am", "second")
    shallow = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "-q", "--depth", "1", f"file://{repo}", str(shallow)],
        check=True,
        capture_output=True,
    )
    result = check(shallow)
    assert result.returncode == 1
    assert "shallow" in result.stdout


def test_plan_has_one_deviations_section_at_the_end() -> None:
    text = (ROOT / "PLAN.md").read_text(encoding="utf-8")
    headings = re.findall(r"^## .+$", text, flags=re.MULTILINE)
    assert headings.count("## Deviations") == 1
    assert headings[-1] == "## Deviations"


def test_plan_covers_every_item_the_freeze_needs() -> None:
    text = (ROOT / "PLAN.md").read_text(encoding="utf-8")
    for heading in [
        "## Hypotheses",
        "### Summary state",
        "## Seeds and question sets",
        "### System text",
        "### Nudge sentence",
        "### Search tool",
        "## Arms",
        "## Intervals",
        "## Pilot",
        "## Sizing rule",
    ]:
        assert re.search(rf"^{re.escape(heading)}$", text, flags=re.MULTILINE), heading
    hypotheses = text.split("## Hypotheses", 1)[1].split("\n## ", 1)[0]
    assert len(re.findall(r"^\d\. \*\*", hypotheses, flags=re.MULTILINE)) == 4
    assert hypotheses.count("*Passes if*") == 4
