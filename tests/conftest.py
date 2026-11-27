"""Fixtures shared by every test."""

import os

import pytest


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
