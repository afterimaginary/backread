"""Repositories for spend-guard tests: one the guard accepts, and the pieces to build others."""

import subprocess
from pathlib import Path

import pytest

from backread_exp import cost


def git(repo: Path, *args: str) -> None:
    """Run git in `repo` with a fixed identity, no signing and no hooks."""
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "tag.gpgsign=false",
            "-c",
            "core.hooksPath=/dev/null",
            *args,
        ],
        check=True,
        capture_output=True,
    )


def unfrozen_repo(tmp_path: Path) -> Path:
    """A repository with one commit and no `plan-frozen` tag."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "commit", "-q", "--allow-empty", "-m", "plan")
    return repo


def pin_plan_frozen_at_head(repo: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """Make `repo`'s HEAD the commit `plan-frozen` must point at, and return it."""
    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    monkeypatch.setattr(cost, "PLAN_FROZEN_AT", head)
    return head


def freeze(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Tag `repo`'s HEAD `plan-frozen` and make it the commit the spend guard expects."""
    pin_plan_frozen_at_head(repo, monkeypatch)
    git(repo, "tag", "plan-frozen")
    return repo


def frozen_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repository whose `plan-frozen` tag is on the commit the spend guard expects."""
    return freeze(unfrozen_repo(tmp_path), monkeypatch)
