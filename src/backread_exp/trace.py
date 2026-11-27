"""The trace schema: one JSON line per question, written and read back.

A run lives in one directory with two files:

- `traces.jsonl`: one `Trace` per question, with everything needed to re-check its score.
- `contexts.jsonl`: what each reader saw, stored once per run and named by its SHA-256 hash.
  Traces refer to a context by that hash, so a 60k-token conversation asked about 19 times is
  saved once.

Both files are plain JSON Lines while the run is open, flushed after every line, so an
interrupted run loses at most the line being written. `TraceWriter.close` gzips them to
`traces.jsonl.gz` and `contexts.jsonl.gz`. Opening a writer on an existing run resumes it:
the gzipped files are unpacked again, a torn last line is dropped, and `is_done` reports the
questions already answered so the runner can skip them. The format is in docs/trace-format.md.
"""

import gzip
import hashlib
import json
import threading
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import Any, Self, TextIO

from backread_exp.model import Effort, Usage
from backread_exp.scoring import ProbeResult

SCHEMA_VERSION = 1
"""Written into every trace line. Reading refuses any other version."""

TRACES = "traces.jsonl"
CONTEXTS = "contexts.jsonl"


@dataclass(frozen=True)
class ToolCall:
    """One tool call the reader made and the result it was given."""

    id: str
    name: str
    input: dict[str, Any]
    result: str
    """The tool result text sent back, including a refusal once the search limit is reached."""


type QuestionId = tuple[str, str, int, str]
"""(arm, case id, cycle, question key): what a resumed run skips once it has a trace."""


@dataclass(frozen=True)
class Trace:
    """Everything about one question in one run."""

    run_id: str
    arm: str
    model: str
    effort: Effort
    case_id: str
    cycle: int
    question_key: str
    family: str
    context_ref: str
    """The SHA-256 of the context the reader saw, as returned by `TraceWriter.store_context`."""
    tool_calls: list[ToolCall]
    replies: list[dict[str, Any]]
    """Every raw model reply, in order, as `Reply.raw`."""
    answer: object
    """The parsed answer passed to the scorer, or None if none could be parsed."""
    result: ProbeResult
    """The scorer's fields."""
    usage: Usage
    """Tokens summed over every request for this question."""
    usd: float
    started_at: datetime
    finished_at: datetime
    schema: int = field(default=SCHEMA_VERSION, kw_only=True)

    @property
    def question_id(self) -> QuestionId:
        return (self.arm, self.case_id, self.cycle, self.question_key)

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "run_id": self.run_id,
            "arm": self.arm,
            "model": self.model,
            "effort": self.effort,
            "case_id": self.case_id,
            "cycle": self.cycle,
            "question_key": self.question_key,
            "family": self.family,
            "context_ref": self.context_ref,
            "tool_calls": [asdict(call) for call in self.tool_calls],
            "replies": self.replies,
            "answer": self.answer,
            "result": self.result.model_dump(mode="json"),
            "usage": asdict(self.usage),
            "usd": self.usd,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat(),
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Self:
        _check_schema(data)
        return cls(
            run_id=data["run_id"],
            arm=data["arm"],
            model=data["model"],
            effort=data["effort"],
            case_id=data["case_id"],
            cycle=data["cycle"],
            question_key=data["question_key"],
            family=data["family"],
            context_ref=data["context_ref"],
            tool_calls=[ToolCall(**call) for call in data["tool_calls"]],
            replies=data["replies"],
            answer=data["answer"],
            result=ProbeResult.model_validate(data["result"]),
            usage=Usage(**data["usage"]),
            usd=data["usd"],
            started_at=datetime.fromisoformat(data["started_at"]),
            finished_at=datetime.fromisoformat(data["finished_at"]),
        )


def context_ref(text: str) -> str:
    """The name a context is stored under: the SHA-256 of its UTF-8 bytes, in hex."""
    return hashlib.sha256(text.encode()).hexdigest()


class TraceWriter:
    """Appends traces and contexts to a run directory, resuming whatever is already there.

    Safe to share between threads. Use as a context manager, or call `close` to gzip the files.
    """

    def __init__(self, run_dir: Path) -> None:
        run_dir.mkdir(parents=True, exist_ok=True)
        self.run_dir = run_dir
        self._lock = threading.Lock()
        for name in (TRACES, CONTEXTS):
            _reopen(run_dir / name)
        self._done = {_question_id(line) for line in _read(run_dir / TRACES)}
        self._contexts = {line["ref"] for line in _read(run_dir / CONTEXTS)}
        self._traces_file = (run_dir / TRACES).open("a", encoding="utf-8")
        self._contexts_file = (run_dir / CONTEXTS).open("a", encoding="utf-8")

    def is_done(self, question: QuestionId) -> bool:
        """Whether this run already has a trace for (arm, case id, cycle, question key)."""
        with self._lock:
            return question in self._done

    def store_context(self, text: str) -> str:
        """Save a context unless this run already has it, and return its reference."""
        ref = context_ref(text)
        with self._lock:
            if ref not in self._contexts:
                _append(self._contexts_file, {"ref": ref, "text": text})
                self._contexts.add(ref)
        return ref

    def write(self, trace: Trace) -> None:
        """Append one trace. Its context must be stored first, and its question not yet done."""
        with self._lock:
            if trace.context_ref not in self._contexts:
                raise ValueError(f"context {trace.context_ref} is not stored in this run")
            if trace.question_id in self._done:
                raise ValueError(f"this run already has a trace for {trace.question_id}")
            _append(self._traces_file, trace.to_json())
            self._done.add(trace.question_id)

    def close(self) -> None:
        """Close both files and gzip them. A later writer on the same directory resumes."""
        with self._lock:
            if self._traces_file.closed:
                return
            self._traces_file.close()
            self._contexts_file.close()
            for name in (TRACES, CONTEXTS):
                _compress(self.run_dir / name)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()


def read_traces(run_dir: Path) -> Iterator[Trace]:
    """Every trace in a run, in the order written, whether the run is closed or still open."""
    for line in _read(run_dir / TRACES):
        yield Trace.from_json(line)


def read_contexts(run_dir: Path) -> dict[str, str]:
    """Every context in a run, by reference."""
    return {line["ref"]: line["text"] for line in _read(run_dir / CONTEXTS)}


def _append(file: TextIO, data: dict[str, Any]) -> None:
    file.write(json.dumps(data, ensure_ascii=False) + "\n")
    file.flush()


def _gz(path: Path) -> Path:
    return path.with_name(path.name + ".gz")


def _complete_lines(path: Path) -> list[str]:
    """The complete lines of the open file if there is one, else of the gzipped one.

    An open file wins because closing writes the gzipped copy before removing the open one. A
    torn last line, left by an interrupted run, is not complete and is dropped. Lines split on
    newline only: JSON escapes it inside strings, but leaves other Unicode line breaks as they are.
    """
    if path.exists():
        text = path.read_text(encoding="utf-8")
    elif _gz(path).exists():
        text = gzip.decompress(_gz(path).read_bytes()).decode()
    else:
        return []
    return text.split("\n")[:-1]


def _read(path: Path) -> Iterator[dict[str, Any]]:
    for line in _complete_lines(path):
        yield json.loads(line)


def _reopen(path: Path) -> None:
    """Ready a file for appending again: unpack it if gzipped, and cut any torn last line.

    Nothing is rewritten in place, so an interruption here loses no complete line.
    """
    if path.exists():
        with path.open("r+b") as file:
            data = file.read()
            if data and not data.endswith(b"\n"):
                file.truncate(data.rfind(b"\n") + 1)
    elif _gz(path).exists():
        partial = path.with_name(path.name + ".partial")
        partial.write_bytes(gzip.decompress(_gz(path).read_bytes()))
        partial.replace(path)
    _gz(path).unlink(missing_ok=True)


def _question_id(data: dict[str, Any]) -> QuestionId:
    _check_schema(data)
    return (data["arm"], data["case_id"], data["cycle"], data["question_key"])


def _check_schema(data: dict[str, Any]) -> None:
    if data.get("schema") != SCHEMA_VERSION:
        raise ValueError(
            f"trace schema {data.get('schema')!r}, but this reader knows {SCHEMA_VERSION}"
        )


def _compress(path: Path) -> None:
    """Gzip `path` next to itself, then remove it. The output has no timestamp or file name."""
    partial = path.with_name(path.name + ".gz.partial")
    partial.write_bytes(gzip.compress(path.read_bytes(), mtime=0))
    partial.replace(_gz(path))
    path.unlink()
