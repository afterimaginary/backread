"""The plan-frozen check, run against throwaway git repositories, and the shape of PLAN.md.

Every git call here relies on the autouse `isolate_from_git_hooks` fixture in conftest.py, which
drops `GIT_*` variables so a pre-push hook's `GIT_DIR` can't point these commands at this repo.
"""

import json
import re
import runpy
import subprocess
import sys
from pathlib import Path

import pytest
from spend_fixtures import git

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_plan_frozen.py"

PLAN = """# Plan

## Hypotheses

1. Something passes.

## Deviations

- None yet.
"""


def check(repo: Path, frozen_at: str | None) -> subprocess.CompletedProcess[str]:
    """Run the check in `repo`, expecting the tag at `frozen_at`, or at the script's own
    `FROZEN_AT` when None."""
    args = [] if frozen_at is None else ["--frozen-at", frozen_at]
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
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
    git_dir = subprocess.run(
        ["git", "rev-parse", "--absolute-git-dir"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    assert Path(git_dir.stdout.strip()).resolve() == (repo / ".git").resolve()
    (repo / "PLAN.md").write_text(PLAN)
    git(repo, "add", "PLAN.md")
    git(repo, "commit", "-q", "-m", "plan")
    return repo


def head(repo: Path) -> str:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def freeze(repo: Path) -> str:
    """Tag HEAD `plan-frozen` and return the commit it points at."""
    git(repo, "tag", "plan-frozen")
    return head(repo)


def test_fails_when_the_tag_is_missing(repo: Path) -> None:
    # A `--no-tags` clone, or the tag deleted on the remote, must not pass as "not frozen yet".
    result = check(repo, head(repo))
    assert result.returncode == 1
    assert "missing" in result.stdout


def test_fails_when_the_tag_has_moved(repo: Path) -> None:
    frozen_at = freeze(repo)
    (repo / "PLAN.md").write_text(PLAN.replace("Something passes", "Something else passes"))
    git(repo, "commit", "-q", "-am", "edit")
    git(repo, "tag", "-f", "plan-frozen")
    result = check(repo, frozen_at)
    assert result.returncode == 1
    assert f"not {frozen_at}" in result.stdout


def test_fails_when_the_tag_is_not_at_the_recorded_commit(repo: Path) -> None:
    # Without --frozen-at the tag must point at the script's FROZEN_AT, which no test repo has.
    freeze(repo)
    result = check(repo, None)
    assert result.returncode == 1
    assert runpy.run_path(str(SCRIPT))["FROZEN_AT"] in result.stdout


def test_an_annotated_tag_at_the_recorded_commit_passes(repo: Path) -> None:
    git(repo, "tag", "-a", "plan-frozen", "-m", "freeze")
    assert check(repo, head(repo)).returncode == 0


def test_passes_when_unchanged(repo: Path) -> None:
    frozen_at = freeze(repo)
    assert check(repo, frozen_at).returncode == 0


def test_passes_when_only_deviations_change(repo: Path) -> None:
    frozen_at = freeze(repo)
    (repo / "PLAN.md").write_text(PLAN.replace("- None yet.", "- 2026-12-01: fewer cases."))
    assert check(repo, frozen_at).returncode == 0


def test_fails_when_a_line_above_deviations_changes(repo: Path) -> None:
    frozen_at = freeze(repo)
    (repo / "PLAN.md").write_text(PLAN.replace("Something passes", "Something else passes"))
    result = check(repo, frozen_at)
    assert result.returncode == 1
    assert "+1. Something else passes." in result.stdout


def test_fails_when_a_committed_change_is_checked_out(repo: Path) -> None:
    frozen_at = freeze(repo)
    (repo / "PLAN.md").write_text(PLAN.replace("# Plan", "# Plan, revised"))
    git(repo, "commit", "-q", "-am", "edit")
    assert check(repo, frozen_at).returncode == 1


def test_fails_when_a_recorded_deviation_is_removed(repo: Path) -> None:
    (repo / "PLAN.md").write_text(PLAN.replace("- None yet.", "- 2026-12-01: fewer cases."))
    git(repo, "commit", "-q", "-am", "deviation")
    frozen_at = freeze(repo)
    (repo / "PLAN.md").write_text(PLAN)
    result = check(repo, frozen_at)
    assert result.returncode == 1
    assert "- 2026-12-01: fewer cases." in result.stdout


def test_passes_when_deviations_are_added_after_recorded_ones(repo: Path) -> None:
    (repo / "PLAN.md").write_text(PLAN.replace("- None yet.", "- 2026-12-01: fewer cases."))
    git(repo, "commit", "-q", "-am", "deviation")
    frozen_at = freeze(repo)
    (repo / "PLAN.md").write_text(
        PLAN.replace("- None yet.", "- 2026-12-01: fewer cases.\n- 2026-12-02: Sonnet at high.")
    )
    assert check(repo, frozen_at).returncode == 0


def test_compares_against_the_tag_not_a_same_named_ref(repo: Path) -> None:
    frozen_at = freeze(repo)
    (repo / "PLAN.md").write_text(PLAN.replace("Something passes", "Something else passes"))
    git(repo, "commit", "-q", "-am", "edit")
    # `plan-frozen` alone would resolve to refs/plan-frozen before refs/tags/plan-frozen.
    git(repo, "update-ref", "refs/plan-frozen", "HEAD")
    assert check(repo, frozen_at).returncode == 1


def test_fails_when_the_deviations_heading_is_removed(repo: Path) -> None:
    frozen_at = freeze(repo)
    (repo / "PLAN.md").write_text(PLAN.replace("## Deviations\n", ""))
    assert check(repo, frozen_at).returncode == 1


def test_fails_when_plan_is_deleted(repo: Path) -> None:
    frozen_at = freeze(repo)
    (repo / "PLAN.md").unlink()
    assert check(repo, frozen_at).returncode == 1


def test_refuses_a_shallow_clone(repo: Path, tmp_path: Path) -> None:
    frozen_at = freeze(repo)
    (repo / "PLAN.md").write_text(PLAN.replace("- None yet.", "- A later note."))
    git(repo, "commit", "-q", "-am", "second")
    shallow = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "-q", "--depth", "1", f"file://{repo}", str(shallow)],
        check=True,
        capture_output=True,
    )
    result = check(shallow, frozen_at)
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


def test_plan_pins_the_values_the_issue_lists() -> None:
    text = (ROOT / "PLAN.md").read_text(encoding="utf-8")
    for value in [
        # Search caps
        "search(query, k=3, snippet_chars=500, total_chars=1600)",
        "At most **3 calls per question**",
        # Reader models and efforts
        "| Main | `claude-haiku-5-5` | `high` |",
        "| Second model | `claude-sonnet-5-5` | `medium` |",
        # Seeds
        "| Case order | `20261126` |",
        "| Question sampling | `20261127` |",
        "| Bootstrap | `20261128` |",
        # Bootstrap
        "1,000 resamples",
        # Sizing rule
        "48, then 24, then 12 cases",
        "48, then 32, 24, 16, 12 cases",
        "**$60**",
    ]:
        assert value in text, value
    for state in ["*held*", "*missing*", "*misled*"]:
        assert f"| {state} |" in text, state
    gates = text.split("## Pilot", 1)[1].split("\n## ", 1)[0]
    rows = re.findall(r"^\| (Floor|Ceiling|Usable answers|Caching|Cost) \|", gates, re.MULTILINE)
    assert rows == ["Floor", "Ceiling", "Usable answers", "Caching", "Cost"]
    for block in ["### System text", "### Nudge sentence", "### Search tool"]:
        section = text.split(block, 1)[1]
        assert "```text\n" in section.split("\n### ", 1)[0], block


def test_tag_ruleset_blocks_deleting_or_moving_the_tag() -> None:
    ruleset = json.loads((ROOT / ".github" / "rulesets" / "plan-frozen.json").read_text())
    assert ruleset["target"] == "tag"
    assert ruleset["enforcement"] == "active"
    assert ruleset["conditions"]["ref_name"]["include"] == ["refs/tags/plan-frozen"]
    assert {rule["type"] for rule in ruleset["rules"]} >= {"deletion", "update"}
    assert ruleset["bypass_actors"] == []
