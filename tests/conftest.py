"""Fixtures shared by every test."""

import os
from collections.abc import Iterator

import pytest
import write_guard

write_guard.enable()  # from here, before any test module is imported


@pytest.fixture(autouse=True)
def isolate_from_git_hooks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drop every `GIT_*` variable for the length of each test.

    The pre-push hook runs `make ready`, and git exports `GIT_DIR` (and sometimes
    `GIT_INDEX_FILE` and others) to hooks. A test that runs git in a temporary directory
    would inherit them and act on this repository instead: a `git init` there once set
    `core.bare = true` in the real config and a test commit landed on the real branch.
    """
    for key in [key for key in os.environ if key.startswith("GIT_")]:
        monkeypatch.delenv(key)


@pytest.fixture(scope="session", autouse=True)
def protect_results_and_data() -> Iterator[None]:
    """Refuse every write under the repository's `results/` and `data/` for the whole session,
    collection and module and session fixtures included (`write_guard`), and fail on any left
    unreported once the last test is done."""
    yield
    write_guard.disable()
    fail_if_refused()


@pytest.fixture(autouse=True)
def guard_results_and_data() -> Iterator[None]:
    """Fail the test if anything tried to write under `results/` or `data/`, even when the
    code caught the error: a write refused in a module fixture fails the first test using it."""
    yield
    fail_if_refused()


def fail_if_refused() -> None:
    if refused := write_guard.take_refused():
        pytest.fail("tried to write under results/ or data/:\n" + "\n".join(refused))
