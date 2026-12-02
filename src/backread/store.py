"""Finds the session transcript to search and loads it with its search index, cached on disk.
Standard library only.

`find_transcript()` picks the newest main transcript in the Claude Code project folder for the
working directory, or for the nearest parent folder that has one. `load(path)` parses it with
`backread.transcript` and builds a `backread.search.Index` over its records, or reads both from
the cache.

The cache holds one file per transcript under `$BACKREAD_CACHE_DIR`, else
`$XDG_CACHE_HOME/backread`, else `~/.cache/backread`. It is keyed by a hash of the transcript up
to and including its last compaction boundary, plus this package's code. Transcripts are only
ever appended to, so the conversation after the boundary can grow without invalidating the
cache, and a new compaction does invalidate it. Subagent transcripts are not hashed: the parser
only takes their lines written before the boundary, which don't change afterwards. Nothing runs
in the background; a cache that can't be read or written is rebuilt or skipped.

A cached index can be a few times the size of its transcript, so the folder is kept small: after
each write it keeps the `CACHE_MAX_FILES` most recently used files, and drops older ones once
together they pass `CACHE_MAX_BYTES`. The file just written is always kept, and a cache hit
counts as a use.

The cache is a pickle, which can run code when loaded, so it is used only in a folder that
belongs to the user and that no one else can write to (created with mode 0700, files 0600).
"""

import contextlib
import hashlib
import os
import pickle
import re
import string
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from backread import __version__
from backread.search import Index
from backread.transcript import BOUNDARY_SUBTYPE, Transcript, is_boundary, parse_line, read

CACHE_FORMAT = 1
"""Bumped when the cached payload's shape changes."""

CACHE_MAX_FILES = 8
"""How many cached transcripts are kept: the most recently used."""

CACHE_MAX_BYTES = 512 * 1024 * 1024
"""How much the cache folder may hold. The newest file is kept even if it alone is larger."""

CACHE_FILE = re.compile(r"[0-9a-f]{32}\.pickle")
"""backread's cache file names. Eviction touches nothing else in the folder."""

STALE_TEMPORARY_SECONDS = 3600
"""A partial write (`tmp*.tmp`) older than this was left by a process that died, and is removed."""

# Claude Code names a project folder after the session's working directory, with every UTF-16
# code unit other than an ASCII letter or digit replaced by `-` (so a character outside the Basic
# Multilingual Plane, such as an emoji, becomes `--`). A name longer than 200 code units is cut to
# 200 and followed by `-` and a hash of the full path. Checked against Claude Code 2.1.327.
ALPHANUMERIC = frozenset(string.ascii_letters + string.digits)
MAX_FOLDER_NAME = 200

CWD_SEARCH_LINES = 50
"""How many lines of a transcript are read for its `cwd` (the first records carry none)."""

# Every compaction boundary line contains this; lines without it are not parsed.
BOUNDARY_MARKER = BOUNDARY_SUBTYPE.encode()


class TranscriptNotFound(Exception):
    """No transcript in the Claude Code project folder for the working directory or its parents."""


@dataclass(frozen=True)
class Loaded:
    """A transcript and the search index over its records."""

    transcript: Transcript
    index: Index


def claude_dir() -> Path:
    """Claude Code's configuration folder: `$CLAUDE_CONFIG_DIR`, else `~/.claude`."""
    configured = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(configured).expanduser() if configured else Path.home() / ".claude"


def project_folder(directory: Path) -> Path:
    """The folder Claude Code keeps the transcripts of sessions started in `directory` in."""
    return claude_dir() / "projects" / folder_name(str(directory))


def folder_name(path: str) -> str:
    """The project folder name Claude Code derives from a working directory's path."""
    units = _code_units(path)
    name = _replaced(units)
    if len(name) <= MAX_FOLDER_NAME:
        return name
    return f"{name[:MAX_FOLDER_NAME]}-{_base36(abs(_string_hash(units)))}"


def _code_units(path: str) -> list[int]:
    """The path's UTF-16 code units, as Claude Code sees them. Node reads a path that isn't
    valid UTF-8 with U+FFFD in place of each bad byte, where Python keeps lone surrogates."""
    data = os.fsencode(path).decode("utf-8", "replace").encode("utf-16-le")
    return [int.from_bytes(data[i : i + 2], "little") for i in range(0, len(data), 2)]


def _replaced(units: list[int]) -> str:
    return "".join(chr(u) if chr(u) in ALPHANUMERIC else "-" for u in units)


def _string_hash(units: list[int]) -> int:
    """Claude Code's string hash: `h = h * 31 + unit`, wrapped to a signed 32-bit integer."""
    value = 0
    for unit in units:
        value = (value * 31 + unit) & 0xFFFFFFFF
    return value - (1 << 32) if value >= 1 << 31 else value


def _base36(number: int) -> str:
    digits = string.digits + string.ascii_lowercase
    out = ""
    while True:
        number, digit = divmod(number, 36)
        out = digits[digit] + out
        if number == 0:
            return out


def find_transcript() -> Path:
    """The most recently written main transcript for the working directory, or for its nearest
    parent folder with any. Raises `TranscriptNotFound` when there is none."""
    cwd = Path.cwd()
    for directory in (cwd, *cwd.parents):
        newest = max(_transcripts(directory), key=_modified, default=None)
        if newest is not None:
            return newest
    raise TranscriptNotFound(
        f"No Claude Code transcript found for {Path.cwd()} or its parent folders under "
        f"{claude_dir() / 'projects'}. Pass the session's transcript with --transcript "
        "(~/.claude/projects/<project>/<session-id>.jsonl)."
    )


def _transcripts(directory: Path) -> list[Path]:
    """The main transcripts of sessions started in `directory`.

    When a cut folder name finds none, Claude Code also looks in folders with the same first 200
    characters, which a version that hashed the path differently may have left, and keeps those
    whose transcripts record this directory as their `cwd`. So does this.
    """
    folder = project_folder(directory)
    found = list(folder.glob("*.jsonl"))
    if found or len(folder.name) <= MAX_FOLDER_NAME:
        return found
    full_name = _replaced(_code_units(str(directory)))
    candidates = folder.parent.glob(f"{folder.name[:MAX_FOLDER_NAME]}-*/*.jsonl")
    return [path for path in candidates if _recorded_name(path) == full_name]


def _recorded_name(transcript: Path) -> str | None:
    """The uncut folder name of the first `cwd` among the transcript's first lines."""
    try:
        with transcript.open(encoding="utf-8", errors="replace") as file:
            for _, line in zip(range(CWD_SEARCH_LINES), file, strict=False):
                record = parse_line(line)
                if record is not None and isinstance(cwd := record.get("cwd"), str):
                    return _replaced(_code_units(cwd))
    except OSError:
        pass
    return None


def _modified(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return -1.0


def cache_dir() -> Path:
    """Where indexes are cached: `$BACKREAD_CACHE_DIR`, else `$XDG_CACHE_HOME/backread`, else
    `~/.cache/backread`."""
    if configured := os.environ.get("BACKREAD_CACHE_DIR"):
        return Path(configured).expanduser()
    base = os.environ.get("XDG_CACHE_HOME")
    return (Path(base).expanduser() if base else Path.home() / ".cache") / "backread"


def load(path: Path) -> Loaded:
    """The transcript at `path` and its index, from the cache when it is current.

    Raises `OSError` when the transcript can't be read.
    """
    key = cache_key(path)
    if key is None:
        # No compaction yet: nothing to search and nothing worth caching.
        transcript = read(path)
        return Loaded(transcript, Index((r.handle, r.text) for r in transcript.records))
    file = cache_dir() / f"{_digest(str(path.resolve()).encode())[:32]}.pickle"
    if (cached := _read_cache(file, key)) is not None:
        with contextlib.suppress(OSError):
            os.utime(file)  # most recently used, so eviction keeps it
        return cached
    # A compaction landing while this reads only makes the next run's key differ, so it rebuilds.
    transcript = read(path)
    loaded = Loaded(transcript, Index((r.handle, r.text) for r in transcript.records))
    _write_cache(file, key, loaded)
    return loaded


def cache_key(path: Path) -> str | None:
    """A hash of the transcript through its last compaction boundary line and of this package's
    code, or `None` when the transcript has no boundary. Raises `OSError` when unreadable."""
    digest = hashlib.sha256()
    through_boundary: str | None = None
    with path.open("rb") as file:
        for line in file:
            digest.update(line)
            if BOUNDARY_MARKER in line and _is_boundary_line(line):
                through_boundary = digest.hexdigest()
    if through_boundary is None:
        return None
    return _digest(f"{through_boundary}:{_code_digest()}".encode())


def _is_boundary_line(line: bytes) -> bool:
    """Whether a raw line is a compaction boundary, read the way `backread.transcript` reads it."""
    record = parse_line(line.decode("utf-8", errors="replace"))
    return record is not None and is_boundary(record)


def _code_digest() -> str:
    """A hash of this package's modules, which decide what is cached, and of its version."""
    digest = hashlib.sha256(f"{CACHE_FORMAT}:{__version__}".encode())
    for module in sorted(Path(__file__).parent.glob("*.py")):
        with contextlib.suppress(OSError):
            digest.update(module.name.encode() + b"\0" + module.read_bytes())
    return digest.hexdigest()


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_cache(file: Path, key: str) -> Loaded | None:
    """The cached transcript and index when `file` holds them under `key`, else `None`. Only a
    file in a private folder is loaded, since loading a pickle can run code."""
    if not (_private(file.parent) and _private(file)):
        return None
    try:
        with file.open("rb") as handle:
            payload: object = pickle.load(handle)
    except Exception:  # a missing, partial or stale cache file is rebuilt, whatever the error
        return None
    if not (isinstance(payload, tuple) and len(payload) == 3):  # pyright: ignore[reportUnknownArgumentType]
        return None
    stored_key, transcript, index = payload  # pyright: ignore[reportUnknownVariableType]
    if stored_key != key or not isinstance(transcript, Transcript) or not isinstance(index, Index):
        return None
    return Loaded(transcript, index)


def _write_cache(file: Path, key: str, loaded: Loaded) -> None:
    """Writes the cache file atomically, only into a private folder. A folder that can't be
    written, or that others could write to, is skipped without an error."""
    with contextlib.suppress(Exception):
        file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not _private(file.parent):
            return
        descriptor, temporary = tempfile.mkstemp(dir=file.parent, suffix=".tmp")
        try:
            with os.fdopen(descriptor, "wb") as handle:
                pickle.dump((key, loaded.transcript, loaded.index), handle, pickle.HIGHEST_PROTOCOL)
            os.replace(temporary, file)
        finally:
            with contextlib.suppress(OSError):
                os.unlink(temporary)
        evict(file.parent, keep=file)


def evict(folder: Path, keep: Path) -> None:
    """Removes backread's cache files past the newest `CACHE_MAX_FILES`, or past
    `CACHE_MAX_BYTES` counted from the newest, never `keep`, and partial writes older than
    `STALE_TEMPORARY_SECONDS`. Files that vanish or can't be removed are left alone."""
    files: list[tuple[float, int, Path]] = []
    now = time.time()
    for path in folder.iterdir():
        with contextlib.suppress(OSError):
            info = path.stat()
            if CACHE_FILE.fullmatch(path.name):
                files.append((info.st_mtime, info.st_size, path))
            elif _is_temporary(path.name) and now - info.st_mtime > STALE_TEMPORARY_SECONDS:
                path.unlink()
    files.sort(key=lambda f: (f[2] != keep, -f[0]))  # `keep` first, then newest first
    total = 0
    for count, (_, size, path) in enumerate(files, start=1):
        total += size
        if path != keep and (count > CACHE_MAX_FILES or total > CACHE_MAX_BYTES):
            with contextlib.suppress(OSError):
                path.unlink()


def _is_temporary(name: str) -> bool:
    """Whether `name` is a partial write's, as `tempfile.mkstemp` names it in `_write_cache`."""
    return name.startswith(tempfile.gettempprefix()) and name.endswith(".tmp")


def _private(path: Path) -> bool:
    """Whether `path` exists, belongs to this user, and no one else can write to it."""
    try:
        info = path.stat()
    except OSError:
        return False
    owner = os.getuid() if hasattr(os, "getuid") else info.st_uid
    return info.st_uid == owner and not info.st_mode & 0o022
