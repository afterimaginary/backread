"""The grid runner: every question of a run, in each of its arms, with bounded concurrency.

A run is one directory, `results/runs/<run id>/`, holding:

- the traces and contexts (`backread_exp.trace`), one trace per (arm, case, cycle, question);
- `run.json`: what the run is (model, effort, question set, harness hash, commit);
- `estimate.json`: the estimate for the whole grid the run was last started with, which the
  pilot's cost gate compares with what the pilot cost;
- `run.lock`: held while a runner has the directory open.

How a run goes (`python -m backread_exp run`, in `backread_exp.__main__`):

- **Which questions.** The committed manifest's question set (`backread_exp.sample`) for the
  first *n* cases in case order, asked in each arm. `grid` lists them by case, cycle, arm and
  manifest order.
- **Size.** More than `PILOT_CASES` cases needs `results/pilot-gates.json` to say pass for the
  current harness hash (`backread_exp.gates`), so the full run can't start before a pilot passed
  on the same code and prompts.
- **Concurrency.** At most `concurrency` questions are in flight.
- **Caching.** In `ceiling`, questions share a cached prefix within a case, cycle and answer
  schema (`scoring.schema_key`): the API caches the schema with the prompt. The first remaining
  question of each finishes before the rest of them start, so it writes the cached conversation
  and the rest read it. The rest then go ahead of everything else waiting, so they start well
  inside the cache's 5 minutes.
- **Resuming.** Running again with the same run id skips every question that already has a
  trace, so an interrupted run picks up where it stopped and never writes a trace twice. It
  refuses if `run.json` names a different model, effort, question set or harness, or if another
  runner holds the directory.
- **Stopping.** The first error stops the run: nothing new starts, questions in flight finish,
  and the error is raised. A paid run also stops its spend guard, so a question in flight that
  needs another call fails rather than making it; the ones that finish are traced, and calls
  already made stay in the ledger. A refusal is an answer, not an error.
"""

import fcntl
import heapq
import itertools
import json
import subprocess
import threading
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from backread_exp.arms import ARMS, Arm, MemoryStore, prompt_for
from backread_exp.cost import RunStoppedError
from backread_exp.dataset import Case, Question
from backread_exp.gates import gates_passed
from backread_exp.model import Effort, Model
from backread_exp.reader import Price, Prompt, Slot, answer_question
from backread_exp.sample import Entry, QuestionSet
from backread_exp.scoring import schema_key
from backread_exp.trace import QuestionId, Trace, TraceWriter

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNS_DIR = REPO_ROOT / "results" / "runs"
GATES_FILE = REPO_ROOT / "results" / "pilot-gates.json"

PILOT_CASES = 3
"""The most cases a run may have before the pilot gates pass."""

RUN_INFO = "run.json"
ESTIMATE = "estimate.json"
LOCK = "run.lock"

CACHED_ARMS: frozenset[Arm] = frozenset({"ceiling"})
"""Arms whose questions for one case, cycle and answer schema share a cached prefix."""


class RunError(Exception):
    """A run can't start as asked."""


# The grid.


@dataclass(frozen=True, slots=True)
class GridItem:
    """One question asked in one arm."""

    arm: Arm
    case_id: str
    cycle: int
    key: str

    @property
    def question_id(self) -> QuestionId:
        return (self.arm, self.case_id, self.cycle, self.key)

    @property
    def group(self) -> tuple[Arm, str, int]:
        """The questions sharing one prompt: same arm, case and cycle."""
        return (self.arm, self.case_id, self.cycle)


def grid(entries: Sequence[Entry], arms: Sequence[Arm]) -> list[GridItem]:
    """Every entry asked in every arm, by case rank, cycle, arm (`ARMS` order), manifest order."""
    unknown = sorted(set(arms) - set(ARMS))
    if unknown:
        raise RunError(f"unknown arms {unknown}; arms are {', '.join(ARMS)}")
    blocks: dict[tuple[int, int], list[Entry]] = {}
    for entry in entries:
        blocks.setdefault((entry.case_rank, entry.cycle), []).append(entry)
    return [
        GridItem(arm, entry.case_id, entry.cycle, entry.key)
        for _, block in sorted(blocks.items(), key=lambda item: item[0])
        for arm in ARMS
        if arm in arms
        for entry in block
    ]


def check_size(n_cases: int, gates_file: Path, harness: str) -> None:
    """Refuse a run past `PILOT_CASES` cases unless the gates file passes for `harness`."""
    if n_cases > PILOT_CASES and not gates_passed(gates_file, harness):
        raise RunError(
            f"{n_cases} cases needs a passing pilot first: {gates_file} must say pass for the "
            f"current harness ({harness[:12]}). Runs of up to {PILOT_CASES} cases need no gates."
        )


# The run directory.


@dataclass(frozen=True, slots=True)
class RunInfo:
    """What a run is, saved as `run.json`. A resume must match it on every field it compares."""

    run_id: str
    model: str
    effort: Effort
    question_set: QuestionSet
    harness_hash: str
    commit: str
    """The commit the run started from, with `-dirty` if the checkout had changes."""
    created_at: str

    COMPARED = ("run_id", "model", "effort", "question_set", "harness_hash")

    def differences(self, other: "RunInfo") -> list[str]:
        return [
            f"{name}: {getattr(self, name)!r} here, {getattr(other, name)!r} in the run"
            for name in self.COMPARED
            if getattr(self, name) != getattr(other, name)
        ]


def current_commit(repo: Path = REPO_ROOT) -> str:
    """`HEAD`'s commit, marked `-dirty` if tracked files have changed."""

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
        ).stdout.strip()

    commit = git("rev-parse", "HEAD")
    return commit + ("-dirty" if git("status", "--porcelain", "--untracked-files=no") else "")


@contextmanager
def open_run(run_dir: Path, info: RunInfo) -> Generator[RunInfo]:
    """Hold `run_dir` for this runner, creating it or checking it matches `info`.

    Yields the run's saved info: `info` for a new run, the first attempt's for a resumed one.
    """
    run_dir.mkdir(parents=True, exist_ok=True)
    with (run_dir / LOCK).open("a") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RunError(f"another runner holds {run_dir}") from None
        path = run_dir / RUN_INFO
        if path.exists():
            try:
                saved = RunInfo(**json.loads(path.read_text(encoding="utf-8")))
            except (ValueError, TypeError) as error:
                raise RunError(f"{path} is not a run's info: {error}") from None
            differences = info.differences(saved)
            if differences:
                raise RunError(
                    f"{run_dir} is a different run ({'; '.join(differences)}); use another run id"
                )
        else:
            saved = info
            _write_json(path, asdict(info))
        yield saved


def write_estimate(run_dir: Path, estimate: Mapping[str, Any]) -> None:
    """Save the estimate for every question the run was started with, done or not.

    Each start rewrites it, so it always covers the whole grid last asked for. For the pilot
    that is the estimate printed before it started, whether or not it was interrupted.
    """
    _write_json(run_dir / ESTIMATE, dict(estimate))


def _write_json(path: Path, data: dict[str, Any]) -> None:
    partial = path.with_name(path.name + ".partial")
    partial.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    partial.replace(path)


# Running.


@dataclass(frozen=True, slots=True)
class Progress:
    """How far a run has got, passed to the progress callback after every question."""

    answered: int
    to_answer: int
    usd: float


def execute(
    items: Sequence[GridItem],
    *,
    run_id: str,
    model: Model,
    effort: Effort,
    cases: Mapping[str, Case],
    memories: MemoryStore,
    writer: TraceWriter,
    price: Price,
    concurrency: int,
    progress: Callable[[Progress], None] | None = None,
    on_error: Callable[[], None] = lambda: None,
) -> list[Trace]:
    """Answer every item `writer` has no trace for yet, and return the new traces.

    After the first error no new question starts, questions in flight finish, and the error is
    raised. `on_error` runs at that first error; a paid run stops its guard there, so no further
    call starts, whether a question in flight needs it or it is waiting for room. A call that
    fails after it may have been billed has already stopped the guard itself.
    """
    if concurrency < 1:
        raise ValueError(f"concurrency must be at least 1, not {concurrency}")
    todo = [item for item in items if not writer.is_done(item.question_id)]
    if len(set(todo)) != len(todo):
        raise ValueError("the grid lists a question twice")
    prompts = _Prompts(cases, memories)

    # A cached prefix's first question runs alone; the rest wait for it, then jump the queue.
    prefixes = {item: cache_prefix(cases, item) for item in todo if item.arm in CACHED_ARMS}
    followers: dict[CachePrefix, list[GridItem]] = {}
    queue = _Queue()
    for item in todo:
        if item in prefixes:
            if prefixes[item] in followers:
                followers[prefixes[item]].append(item)
                continue
            followers[prefixes[item]] = []
        queue.put(_LATER, item)

    traces: list[Trace] = []
    spent = 0.0
    lock = threading.Lock()

    def answer(item: GridItem) -> None:
        nonlocal spent
        trace = answer_question(
            model,
            prompts.get(item),
            question_for(cases, item),
            effort,
            Slot(run_id, item.arm, item.case_id, item.cycle),
            writer,
            price,
        )
        with lock:
            traces.append(trace)
            spent += trace.usd
            report = Progress(len(traces), len(todo), spent)
            waiting = followers.pop(prefixes[item], []) if item in prefixes else []
        for follower in waiting:
            queue.put(_NEXT, follower)
        if progress is not None:
            progress(report)

    _work(queue, answer, concurrency, on_error)
    return traces


type CachePrefix = tuple[Arm, str, int, str]
"""Arm, case, cycle and answer schema: the questions that share one cached prefix."""


def cache_prefix(cases: Mapping[str, Case], item: GridItem) -> CachePrefix:
    return (*item.group, schema_key(question_for(cases, item).format))


_NEXT, _LATER = 0, 1
"""Queue priorities: cached followers go ahead of everything else waiting."""


class _Prompts:
    """Each group's prompt, built once, when its first question starts."""

    def __init__(self, cases: Mapping[str, Case], memories: MemoryStore) -> None:
        self._cases = cases
        self._memories = memories
        self._built: dict[tuple[Arm, str, int], Prompt] = {}
        self._lock = threading.Lock()

    def get(self, item: GridItem) -> Prompt:
        with self._lock:
            if item.group not in self._built:
                case = self._cases[item.case_id]
                self._built[item.group] = prompt_for(item.arm, case, item.cycle, self._memories)
            return self._built[item.group]


class _Queue:
    """A priority queue that knows when no more work can arrive.

    Work counts as outstanding from `put` until `done`, so while a question runs, workers wait
    for the followers it may add instead of exiting.
    """

    def __init__(self) -> None:
        self._heap: list[tuple[int, int, GridItem]] = []
        self._order = itertools.count()
        self._outstanding = 0
        self._stopped = False
        self._ready = threading.Condition()

    def put(self, priority: int, item: GridItem) -> None:
        with self._ready:
            heapq.heappush(self._heap, (priority, next(self._order), item))
            self._outstanding += 1
            self._ready.notify()

    def get(self) -> GridItem | None:
        """The next item, or None once the queue is stopped or all work is done."""
        with self._ready:
            while not self._heap and self._outstanding and not self._stopped:
                self._ready.wait()
            if self._stopped or not self._heap:
                return None
            return heapq.heappop(self._heap)[2]

    def done(self) -> None:
        with self._ready:
            self._outstanding -= 1
            if not self._outstanding:
                self._ready.notify_all()

    def stop(self) -> None:
        with self._ready:
            self._stopped = True
            self._ready.notify_all()


def _work(
    queue: _Queue,
    answer: Callable[[GridItem], None],
    concurrency: int,
    on_error: Callable[[], None],
) -> None:
    """Run `answer` on every queued item in `concurrency` threads; raise the first error.

    `on_error` runs once, at the first error.
    """
    errors: list[BaseException] = []
    lock = threading.Lock()

    def worker() -> None:
        while (item := queue.get()) is not None:
            try:
                answer(item)
            except BaseException as error:
                with lock:
                    first = not errors
                    errors.append(error)
                if first:
                    on_error()
                queue.stop()
            finally:
                queue.done()

    threads = [threading.Thread(target=worker, name=f"reader-{n}") for n in range(concurrency)]
    for thread in threads:
        thread.start()
    try:
        for thread in threads:
            thread.join()
    except BaseException:
        # Interrupted: start nothing new, and let questions in flight finish and be traced
        # before the writer closes, however often the interrupt comes.
        queue.stop()
        while any(thread.is_alive() for thread in threads):
            try:
                for thread in threads:
                    thread.join()
            except BaseException:
                continue
        raise
    if errors:
        # A call refused because the guard stopped can land before the error that stopped it.
        raise next((e for e in errors if not isinstance(e, RunStoppedError)), errors[0])


def question_for(cases: Mapping[str, Case], item: GridItem) -> Question:
    """The question an item asks."""
    for question in cases[item.case_id].cycles[item.cycle].questions:
        if question.key == item.key:
            return question
    raise KeyError(f"{item.case_id} cycle {item.cycle} has no question {item.key!r}")
