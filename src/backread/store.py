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

The cache is a pickle, which can run code when loaded, so it is used only in a folder that
belongs to the user and that no one else can write to (created with mode 0700, files 0600).
"""

import contextlib
import hashlib
import os
import pickle
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from backread import __version__
from backread.search import Index
from backread.transcript import BOUNDARY_SUBTYPE, Transcript, is_boundary, parse_line, read

CACHE_FORMAT = 1
"""Bumped when the cached payload's shape changes."""

# Claude Code names a project folder after the session's working directory, with every
# character other than an ASCII letter or digit replaced by `-`.
NOT_ALPHANUMERIC = re.compile(r"[^A-Za-z0-9]")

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
    return claude_dir() / "projects" / NOT_ALPHANUMERIC.sub("-", str(directory))


def find_transcript() -> Path:
    """The most recently written main transcript for the working directory, or for its nearest
    parent folder with any. Raises `TranscriptNotFound` when there is none."""
    cwd = Path.cwd()
    for directory in (cwd, *cwd.parents):
        transcripts = list(project_folder(directory).glob("*.jsonl"))
        newest = max(transcripts, key=_modified, default=None)
        if newest is not None:
            return newest
    raise TranscriptNotFound(
        f"No Claude Code transcript found for {Path.cwd()} or its parent folders under "
        f"{claude_dir() / 'projects'}. Pass the session's transcript with --transcript "
        "(~/.claude/projects/<project>/<session-id>.jsonl)."
    )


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


def _private(path: Path) -> bool:
    """Whether `path` exists, belongs to this user, and no one else can write to it."""
    try:
        info = path.stat()
    except OSError:
        return False
    owner = os.getuid() if hasattr(os, "getuid") else info.st_uid
    return info.st_uid == owner and not info.st_mode & 0o022
