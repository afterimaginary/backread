"""Tests that run git can't touch the repository whose hook is running them."""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# A test that runs `git init`, `git add`, `git commit` and `git tag` in a temporary directory.
TARGET = "tests/test_plan_frozen.py::test_passes_when_only_deviations_change"


def run(*args: str, cwd: Path, env: dict[str, str] | None = None) -> str:
    return subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, check=True).stdout


def test_git_tests_leave_the_hook_repository_alone(tmp_path: Path) -> None:
    """Run a git-using test the way the pre-push hook does, with `GIT_DIR` pointing at a
    stand-in for the real repository, and check that repository is untouched."""
    real = tmp_path / "real"
    real.mkdir()
    run("git", "init", "-q", cwd=real)
    run(
        "git",
        "-c",
        "user.name=test",
        "-c",
        "user.email=test@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "start",
        cwd=real,
    )
    git_dir = real / ".git"
    config_before = (git_dir / "config").read_bytes()
    refs_before = run("git", "show-ref", cwd=real)

    hook_env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "GIT_DIR": str(git_dir),
        "GIT_INDEX_FILE": str(git_dir / "index"),
    }
    inner = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", TARGET],
        cwd=ROOT,
        env=hook_env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert inner.returncode == 0, inner.stdout + inner.stderr
    assert "1 passed" in inner.stdout
    assert (git_dir / "config").read_bytes() == config_before
    assert run("git", "show-ref", cwd=real) == refs_before
