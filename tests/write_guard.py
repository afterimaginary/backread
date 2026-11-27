"""Stops tests writing under the repository's `results/` and `data/`.

Saved runs, memories, the ledger and the question sets are real results, and a test that writes
there (a runner test once left a run directory in `results/runs/`) silently changes them. An
audit hook sees every file opened for writing and every directory made, renamed or removed in
this process, whatever library does it, and refuses those under either directory while the guard
is on. Reading is untouched.

A refused write raises `ProtectedWriteError` where it happens and is also recorded, so a test
whose code swallows the error still fails at teardown (`conftest.guard_results_and_data`).
Child processes are not covered: the hook lives in this interpreter only. Paths given relative to
a `dir_fd` are not resolved; `shutil.rmtree`, which uses them, is caught by its own event.
"""

import os
import sys
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROTECTED = tuple(os.path.realpath(ROOT / name) for name in ("results", "data"))

_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND

_PATH_EVENTS = {
    # event: the indexes of its arguments that are paths it changes
    "os.mkdir": (0,),
    "os.remove": (0,),
    "os.rmdir": (0,),
    "os.rename": (0, 1),
    "os.truncate": (0,),
    "shutil.rmtree": (0,),
}


class ProtectedWriteError(AssertionError):
    """A test tried to change something under the repository's `results/` or `data/`."""


_state: dict[str, bool] = {"on": False}
refused: list[str] = []
"""Every refused write since the last check, as `event path`."""


def protected_path(path: object) -> str | None:
    """The real path if `path` names something under a protected directory, else None."""
    if not isinstance(path, (str, bytes, os.PathLike)):
        return None  # a file descriptor: opened earlier, and checked then
    real = os.path.realpath(os.fsdecode(path))  # pyright: ignore[reportUnknownArgumentType]
    if any(real == top or real.startswith(top + os.sep) for top in PROTECTED):
        return real
    return None


def _writes(args: tuple[object, ...]) -> bool:
    """Whether an `open` event's mode or flags allow writing."""
    _path, mode, flags = args
    if isinstance(flags, int):
        return bool(flags & _WRITE_FLAGS)
    return isinstance(mode, str) and any(c in mode for c in "wax+")


def _hook(event: str, args: tuple[object, ...]) -> None:
    if not _state["on"]:
        return
    if event == "open":
        paths: tuple[object, ...] = (args[0],) if _writes(args) else ()
    elif event in _PATH_EVENTS:
        paths = tuple(args[i] for i in _PATH_EVENTS[event])
    else:
        return
    for path in paths:
        if (real := protected_path(path)) is not None:
            refused.append(f"{event} {real}")
            raise ProtectedWriteError(
                f"a test tried to write {real}: tests must not change results/ or data/; "
                "pass a temporary directory instead (`--runs-dir`, `--out`, `tmp_path`)"
            )


sys.addaudithook(_hook)  # an audit hook cannot be removed, so `_state` switches it


def enable() -> None:
    _state["on"] = True


def disable() -> None:
    _state["on"] = False


@contextmanager
def paused() -> Generator[None]:
    """Let writes through inside the block: for the guard's own tests to clean up after a
    guard that failed."""
    was = _state["on"]
    _state["on"] = False
    try:
        yield
    finally:
        _state["on"] = was


def take_refused() -> list[str]:
    """The writes refused since the last call, clearing the record."""
    taken = list(refused)
    refused.clear()
    return taken


@contextmanager
def expect_refused() -> Generator[list[str]]:
    """For the guard's own tests: the writes refused inside the block, which are then not
    counted against the test."""
    start = len(refused)
    caught: list[str] = []
    try:
        yield caught
    finally:
        caught += refused[start:]
        del refused[start:]
