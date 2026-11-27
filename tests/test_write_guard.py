"""Tests cannot change the repository's `results/` or `data/`, and can still read them."""

import os
import shutil
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path

import pytest
from write_guard import ROOT, ProtectedWriteError, expect_refused, paused, protected_path


@pytest.fixture(params=["results", "data"])
def protected(request: pytest.FixtureRequest) -> Iterator[Path]:
    """A protected directory, checked afterwards for anything a broken guard let through, which
    is removed again so these tests never leave files in the real directories."""
    top = ROOT / str(request.param)
    before = set(top.iterdir())
    yield top
    with paused():
        leaked = sorted(set(top.iterdir()) - before)
        for path in leaked:
            shutil.rmtree(path) if path.is_dir() else path.unlink()
    assert not leaked, f"the guard let these through: {leaked}"


def test_writing_a_file_is_refused(protected: Path) -> None:
    target = protected / "written-by-a-test.json"
    with expect_refused() as caught, pytest.raises(ProtectedWriteError):
        target.write_text("{}")
    assert not target.exists()
    assert caught == [f"open {os.path.realpath(target)}"]


def test_every_kind_of_change_is_refused(protected: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("x")
    changes = [
        lambda: open(protected / "a.txt", "a"),  # noqa: SIM115
        lambda: os.open(protected / "b.txt", os.O_CREAT | os.O_WRONLY),
        lambda: (protected / "made-by-a-test" / "nested").mkdir(parents=True),
        lambda: shutil.copy(outside, protected / "copied.txt"),
        lambda: outside.rename(protected / "moved.txt"),
        lambda: (protected / "missing.txt").unlink(),
        lambda: os.truncate(protected / "missing.txt", 0),
        lambda: (protected / "missing").rmdir(),
        lambda: shutil.rmtree(protected / "missing"),
    ]
    with expect_refused() as caught:
        for change in changes:
            with pytest.raises(ProtectedWriteError):
                change()
    assert len(caught) == len(changes)
    assert outside.exists()


def test_a_swallowed_refusal_is_still_recorded(protected: Path) -> None:
    with expect_refused() as caught, suppress(Exception):  # as code under test might
        (protected / "swallowed.txt").write_text("x")
    assert len(caught) == 1


def test_a_relative_path_is_resolved(protected: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(ROOT)
    with expect_refused(), pytest.raises(ProtectedWriteError):
        Path(protected.name, "relative.txt").write_text("x")


def test_reading_committed_data_is_allowed() -> None:
    assert (ROOT / "data" / "question-sets.csv").read_text().strip()
    with open(ROOT / "data" / "question-sets.csv", "rb") as file:
        assert file.read(1)


def test_writing_elsewhere_is_allowed(tmp_path: Path) -> None:
    (tmp_path / "results").mkdir()
    (tmp_path / "results" / "ok.txt").write_text("ok")
    assert (tmp_path / "results" / "ok.txt").read_text() == "ok"


def test_only_paths_inside_the_directories_are_protected() -> None:
    assert protected_path(ROOT / "results-elsewhere" / "x") is None
    assert protected_path(ROOT / "database.txt") is None
    assert protected_path(ROOT / "data") is not None
    assert protected_path(3) is None  # a file descriptor
