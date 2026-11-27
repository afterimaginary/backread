"""The grid runner against the fake model: order, concurrency, caching, resume and its refusals."""

import json
import subprocess
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from analysis_fixtures import trace as make_trace
from anthropic.types import MessageParam, ToolChoiceParam, ToolParam
from grid_fixtures import CASES, Memories, entries
from spend_fixtures import frozen_repo

import backread_exp.grid as cli
import backread_exp.run as runner
from backread_exp import gates
from backread_exp.arms import ARMS, Arm, MemoryFiles
from backread_exp.cli import main
from backread_exp.cost import Ledger, LedgerEntry, SpendGuard
from backread_exp.estimate import CharCounter
from backread_exp.gates import harness_hash
from backread_exp.model import AnsweringFake, Effort, Reply, Usage
from backread_exp.reader import SEARCH_TOOL
from backread_exp.run import (
    PILOT_CASES,
    GridItem,
    RunError,
    RunInfo,
    check_size,
    execute,
    grid,
    open_run,
    write_estimate,
)
from backread_exp.scoring import ProbeFormat, schema_key
from backread_exp.trace import Trace, TraceWriter, read_traces


def flat_price(model: str, usage: Usage) -> float:
    return (usage.input + usage.cache_write + usage.cache_read + usage.output) / 1_000_000


def run(
    items: Sequence[GridItem], run_dir: Path, model: Any = None, concurrency: int = 4
) -> list[Trace]:
    with TraceWriter(run_dir) as writer:
        return execute(
            items,
            run_id="run-test",
            model=model or AnsweringFake(),
            effort="high",
            cases=CASES,
            memories=Memories(),
            writer=writer,
            price=flat_price,
            concurrency=concurrency,
        )


ITEMS = grid(entries(), ARMS)


# The grid.


def test_grid_is_every_question_in_every_arm_by_case_cycle_and_arm() -> None:
    assert len(ITEMS) == len(entries()) * len(ARMS)
    assert len(set(ITEMS)) == len(ITEMS)
    first_block = ITEMS[: 3 * len(ARMS)]
    assert {(i.case_id, i.cycle) for i in first_block} == {("case-a", 0)}
    assert [i.arm for i in first_block[::3]] == list(ARMS)
    assert [i.key for i in first_block[:3]] == ["q0", "q1", "q2"]


def test_grid_keeps_only_the_arms_asked_for() -> None:
    items = grid(entries(), ["ceiling", "floor"])
    assert {i.arm for i in items} == {"floor", "ceiling"}
    assert items[0].arm == "floor"  # ARMS order, not the order asked


def test_grid_refuses_an_unknown_arm() -> None:
    with pytest.raises(RunError, match="unknown arms"):
        grid(entries(), ["summary", "bogus"])  # pyright: ignore[reportArgumentType]


# Running.


def test_every_question_gets_one_trace(tmp_path: Path) -> None:
    traces = run(ITEMS, tmp_path)
    saved = list(read_traces(tmp_path))
    assert len(traces) == len(saved) == len(ITEMS)
    assert {t.question_id for t in saved} == {i.question_id for i in ITEMS}
    assert all(t.result.answered or t.result.format == "single" for t in saved)


def test_search_arms_search_and_the_rest_do_not(tmp_path: Path) -> None:
    for trace in run(ITEMS, tmp_path):
        searched = bool(trace.tool_calls)
        assert searched == (trace.arm in ("search", "search-nudged"))


def prefixes(traces: Sequence[Trace]) -> set[tuple[str, int, str]]:
    """The cached prefixes `ceiling` traces need: one per case, cycle and answer schema."""
    return {
        (t.case_id, t.cycle, schema_key(ProbeFormat(t.result.format)))
        for t in traces
        if t.arm == "ceiling"
    }


def test_ceiling_writes_the_cache_once_per_case_cycle_and_answer_schema(tmp_path: Path) -> None:
    ceiling = [t for t in run(ITEMS, tmp_path, concurrency=8) if t.arm == "ceiling"]
    groups = {(t.case_id, t.cycle) for t in ceiling}
    writes = [t for t in ceiling if t.usage.cache_write]
    assert len(writes) == len(prefixes(ceiling)) == 2 * len(groups)
    assert all(t.usage.cache_read for t in ceiling if not t.usage.cache_write)


class Timeline:
    """Wraps the fake, slows every request and records when each starts and ends."""

    def __init__(self, delay: float = 0.02) -> None:
        self.inner = AnsweringFake()
        self.name = self.inner.name
        self.delay = delay
        self.events: list[tuple[str, str, str]] = []
        self.in_flight = 0
        self.most_in_flight = 0
        self._lock = threading.Lock()

    def complete(
        self,
        system: str,
        messages: Sequence[MessageParam],
        tools: Sequence[ToolParam],
        effort: Effort,
        cache_breakpoints: Sequence[int] = (),
        *,
        tool_choice: ToolChoiceParam | None = None,
        output_schema: Mapping[str, Any] | None = None,
    ) -> Reply:
        context, question = (json.dumps(m["content"], default=str) for m in messages[:2])
        context += json.dumps(output_schema, sort_keys=True)  # each schema is its own prefix
        with self._lock:
            self.events.append(("start", context, question))
            self.in_flight += 1
            self.most_in_flight = max(self.most_in_flight, self.in_flight)
        time.sleep(self.delay)
        reply = self.inner.complete(
            system,
            messages,
            tools,
            effort,
            cache_breakpoints,
            tool_choice=tool_choice,
            output_schema=output_schema,
        )
        with self._lock:
            self.events.append(("end", context, question))
            self.in_flight -= 1
        return reply


def test_ceiling_starts_the_rest_only_after_the_first_question_finishes(tmp_path: Path) -> None:
    items = grid(entries(), ["ceiling", "summary"])
    model = Timeline()
    run(items, tmp_path, model=model, concurrency=6)
    ceiling = [(kind, c, q) for kind, c, q in model.events if "Staging port is" in c]
    sizes: list[int] = []
    for prefix in {c for _, c, _ in ceiling}:  # a case, cycle and answer schema
        events = [(kind, q) for kind, c, q in ceiling if c == prefix]
        first_question = events[0][1]
        first_end = events.index(("end", first_question))
        assert all(kind == "end" or q == first_question for kind, q in events[: first_end + 1])
        sizes.append(len(events) // 2)
    assert sorted(set(sizes)) == [1, 2]  # one list question and two string ones per cycle


def test_concurrency_is_bounded(tmp_path: Path) -> None:
    model = Timeline()
    run(grid(entries(), ["floor", "summary"]), tmp_path, model=model, concurrency=3)
    assert model.most_in_flight == 3


class FailsAfter:
    """The fake, raising on every request after the first `n`."""

    def __init__(self, n: int) -> None:
        self.inner = AnsweringFake()
        self.name = self.inner.name
        self.left = n
        self._lock = threading.Lock()

    def complete(self, *args: Any, **kwargs: Any) -> Reply:
        with self._lock:
            self.left -= 1
            if self.left < 0:
                raise ConnectionError("the network went away")
        return self.inner.complete(*args, **kwargs)


def test_an_error_stops_the_run_and_is_raised(tmp_path: Path) -> None:
    items = grid(entries(), ["floor"])
    with pytest.raises(ConnectionError):
        run(items, tmp_path, model=FailsAfter(3), concurrency=2)
    assert 0 < len(list(read_traces(tmp_path))) < len(items)


def test_an_interrupted_run_resumes_with_no_duplicate_traces(tmp_path: Path) -> None:
    with pytest.raises(ConnectionError):
        run(ITEMS, tmp_path, model=FailsAfter(20))
    before = {t.question_id for t in read_traces(tmp_path)}
    assert 0 < len(before) < len(ITEMS)

    model = AnsweringFake()
    resumed = run(ITEMS, tmp_path, model=model)
    assert {t.question_id for t in resumed}.isdisjoint(before)

    saved = [t.question_id for t in read_traces(tmp_path)]
    assert len(saved) == len(set(saved)) == len(ITEMS)
    assert run(ITEMS, tmp_path) == []  # a finished run has nothing left


def test_a_resumed_ceiling_group_writes_the_cache_again(tmp_path: Path) -> None:
    items = grid(entries(), ["ceiling"])
    with pytest.raises(ConnectionError):
        run(items, tmp_path, model=FailsAfter(1), concurrency=1)
    resumed = run(items, tmp_path)
    assert len([t for t in resumed if t.usage.cache_write]) == len(prefixes(resumed))


# The run directory.


def info(**changes: Any) -> RunInfo:
    fields: dict[str, Any] = {
        "run_id": "run-test",
        "model": "fake",
        "effort": "high",
        "question_set": "main",
        "harness_hash": "abc",
        "commit": "123",
        "created_at": "2026-11-26T00:00:00+00:00",
    }
    return RunInfo(**{**fields, **changes})


def test_a_new_run_saves_its_info(tmp_path: Path) -> None:
    with open_run(tmp_path, info()) as saved:
        assert saved == info()
    assert json.loads((tmp_path / "run.json").read_text())["harness_hash"] == "abc"


def test_a_resume_keeps_the_first_info_and_ignores_commit_and_time(tmp_path: Path) -> None:
    with open_run(tmp_path, info()):
        pass
    with open_run(tmp_path, info(commit="456", created_at="later")) as saved:
        assert saved == info()


@pytest.mark.parametrize(
    "change",
    [
        {"model": "claude-haiku-5-5"},
        {"effort": "low"},
        {"question_set": "second-model"},
        {"harness_hash": "def"},
    ],
)
def test_a_resume_refuses_a_different_run(tmp_path: Path, change: dict[str, Any]) -> None:
    with open_run(tmp_path, info()):
        pass
    with pytest.raises(RunError, match="different run"), open_run(tmp_path, info(**change)):
        pass


def test_two_runners_cannot_hold_one_run(tmp_path: Path) -> None:
    with (
        open_run(tmp_path, info()),
        pytest.raises(RunError, match="another runner"),
        open_run(tmp_path, info()),
    ):
        pass
    with open_run(tmp_path, info()):  # released
        pass


def test_each_start_rewrites_the_estimate(tmp_path: Path) -> None:
    write_estimate(tmp_path, {"total_usd": 1.5})
    write_estimate(tmp_path, {"total_usd": 0.2})
    assert json.loads((tmp_path / "estimate.json").read_text())["total_usd"] == 0.2


def test_a_broken_run_info_is_refused(tmp_path: Path) -> None:
    (tmp_path / "run.json").write_text('{"run_id": "x"}')
    with pytest.raises(RunError, match="not a run's info"), open_run(tmp_path, info()):
        pass


# The pilot gates.


def write_gates(path: Path, *, passed: bool, harness: str) -> Path:
    path.write_text(json.dumps({"pass": passed, "harness_hash": harness}))
    return path


def test_up_to_three_cases_need_no_gates(tmp_path: Path) -> None:
    check_size(PILOT_CASES, tmp_path / "missing.json", "abc")


def test_more_than_three_cases_need_a_gates_file(tmp_path: Path) -> None:
    with pytest.raises(RunError, match="passing pilot"):
        check_size(PILOT_CASES + 1, tmp_path / "missing.json", "abc")


def test_more_than_three_cases_need_the_gates_to_pass(tmp_path: Path) -> None:
    gates = write_gates(tmp_path / "gates.json", passed=False, harness="abc")
    with pytest.raises(RunError, match="passing pilot"):
        check_size(PILOT_CASES + 1, gates, "abc")


def test_more_than_three_cases_need_a_pass_for_the_current_harness(tmp_path: Path) -> None:
    gates = write_gates(tmp_path / "gates.json", passed=True, harness="old")
    with pytest.raises(RunError, match="passing pilot"):
        check_size(PILOT_CASES + 1, gates, "new")
    check_size(48, write_gates(tmp_path / "gates.json", passed=True, harness="new"), "new")


# The command.


def lines(capsys: pytest.CaptureFixture[str]) -> list[str]:
    """Everything the command printed since the last call, out and err."""
    out, err = capsys.readouterr()
    return (out + err).splitlines()


def run_args(tmp_path: Path, *extra: str) -> list[str]:
    return ["run", "--arms", "floor", "--model", "fake", "--runs-dir", str(tmp_path), *extra]


def test_the_command_refuses_to_start_without_max_usd(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(run_args(tmp_path, "--cases", "1"))
    assert exit_info.value.code == 2
    assert "--max-usd" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


def test_the_command_refuses_more_than_three_cases_before_loading_anything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def no_loading() -> None:
        raise AssertionError("loaded the cases before checking the gates")

    monkeypatch.setattr(cli, "practice_cases", no_loading)
    gates = write_gates(tmp_path / "gates.json", passed=True, harness="an older harness")
    code = main(run_args(tmp_path, "--cases", "4", "--max-usd", "1", "--gates", str(gates)))
    said = lines(capsys)
    assert code == 1
    assert "passing pilot" in said[0]
    assert harness_hash()[:12] in said[0]
    assert not (tmp_path / "main-fake").exists()


@pytest.fixture
def credentials_found(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let a paid run past its credentials check; its model and counter are faked anyway."""
    monkeypatch.setattr(cli, "require_credentials", lambda: None)


def synthetic_data(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "practice_cases", lambda: CASES)
    monkeypatch.setattr(cli, "read_manifest", entries)


def test_the_command_runs_and_resumes_against_the_fake(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    synthetic_data(monkeypatch)
    args = run_args(tmp_path, "--cases", "2", "--max-usd", "1")
    args[2:3] = ["floor", "search", "ceiling"]
    assert main(args) == 0
    said = lines(capsys)
    run_dir = tmp_path / "main-fake"
    traces = list(read_traces(run_dir))
    assert len(traces) == len(entries()) * 3
    estimate = json.loads((run_dir / "estimate.json").read_text())
    assert estimate["questions"] == len(traces)
    assert set(estimate["by_arm"]) == {"floor", "search", "ceiling"}
    assert json.loads((run_dir / "run.json").read_text())["harness_hash"] == harness_hash()
    first_answer = next(n for n, line in enumerate(said) if "answered" in line)
    assert any(line.startswith("Estimate") for line in said[:first_answer])

    lines(capsys)
    assert main(args) == 0
    said = lines(capsys)
    assert said == [f"Run main-fake in {run_dir}: {len(traces)} of {len(traces)} questions done."]
    assert len(list(read_traces(run_dir))) == len(traces)


def test_a_wider_resume_estimates_the_whole_run_and_what_is_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    synthetic_data(monkeypatch)
    assert main(run_args(tmp_path, "--cases", "1", "--max-usd", "1")) == 0
    lines(capsys)
    assert main(run_args(tmp_path, "--cases", "2", "--max-usd", "1")) == 0
    said = lines(capsys)
    estimate = json.loads((tmp_path / "main-fake" / "estimate.json").read_text())
    assert estimate["questions"] == len(entries())
    assert any(line.startswith(f"Still to run: {len(entries()) // 2} questions") for line in said)


def test_resuming_a_pilot_as_a_full_run_keeps_the_pilot_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The synthetic data has 2 cases, so here the pilot is 1 case and the full run 2.
    synthetic_data(monkeypatch)
    monkeypatch.setattr(gates, "PILOT_CASES", 1)
    monkeypatch.setattr(cli, "PILOT_CASES", 1)
    monkeypatch.setattr(gates, "manifest_case_order", lambda: list(CASES))
    monkeypatch.setattr(
        gates,
        "pilot_questions",
        lambda: [(e.case_id, e.cycle, e.key) for e in cli.select(entries(), "main", 1)],
    )
    run_dir = tmp_path / "main-fake"
    out = tmp_path / "pilot-gates.json"
    assert main(run_args(tmp_path, "--cases", "1", "--max-usd", "1")) == 0
    pilot_estimate = json.loads((run_dir / "estimate.json").read_text())
    gates.main(["--pilot", str(run_dir), "--out", str(out)])
    before = json.loads(out.read_text())

    assert main(run_args(tmp_path, "--cases", "2", "--max-usd", "1")) == 0
    assert json.loads((run_dir / "estimate.json").read_text())["questions"] == len(entries())
    assert json.loads((run_dir / "pilot-estimate.json").read_text()) == pilot_estimate
    gates.main(["--pilot", str(run_dir), "--out", str(out)])
    assert json.loads(out.read_text()) == before
    assert before["gates"]["cost"]["estimate_usd"] == pilot_estimate["total_usd"]
    lines(capsys)


class FailsWhileAnotherAsks:
    """A paid model whose first call fails while a second question waits on its first call.

    The second call returns only once the run's guard has stopped, or after a timeout, so the
    second question's follow-up call shows whether the error stopped further paid calls.
    """

    name = "claude-haiku-5-5"
    max_tokens = 1_000

    def __init__(self, stopped: threading.Event) -> None:
        self.calls = 0
        self._stopped = stopped
        self._both_asking = threading.Barrier(2, timeout=5)
        self._inner = AnsweringFake(self.name)
        self._lock = threading.Lock()

    def complete(self, *args: Any, **kwargs: Any) -> Reply:
        with self._lock:
            self.calls += 1
            call = self.calls
        if call <= 2:
            self._both_asking.wait()
        if call == 1:
            raise ConnectionError("the network went away")
        if call == 2:
            self._stopped.wait(timeout=5)
        return self._inner.complete(*args, **kwargs)


@pytest.mark.usefixtures("credentials_found")
def test_an_error_in_a_paid_run_stops_every_further_paid_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    synthetic_data(monkeypatch)
    repo = frozen_repo(tmp_path, monkeypatch)
    stopped = threading.Event()

    class Guard(SpendGuard):
        def stop(self, reason: str) -> None:
            super().stop(reason)
            stopped.set()

    def guard(run_id: str, *, max_usd: float, since: str) -> Guard:
        return Guard(run_id, max_usd=max_usd, repo=repo, since=since)

    def chars(model: str, say: object) -> CharCounter:
        return CharCounter()

    model = FailsWhileAnotherAsks(stopped)

    def anthropic_model(name: str) -> FailsWhileAnotherAsks:
        return model

    def memory_files(root: Path) -> Memories:
        return Memories()

    monkeypatch.setattr(cli, "SpendGuard", guard)
    monkeypatch.setattr(cli, "AnthropicModel", anthropic_model)
    monkeypatch.setattr(cli, "MemoryFiles", memory_files)
    monkeypatch.setattr(cli, "best_counter", chars)
    args = run_args(tmp_path, "--cases", "1", "--max-usd", "1", "--concurrency", "2")
    args[2:5] = ["search", "--model", model.name]

    with pytest.raises(ConnectionError):
        main(args)

    assert model.calls == 2  # the second question's search never got its follow-up call
    assert stopped.is_set()
    assert len(Ledger(repo / "results" / "ledger.jsonl").entries()) == 2
    assert list(read_traces(tmp_path / f"main-{model.name}")) == []


class PaidFake(AnsweringFake):
    """`AnsweringFake` standing in for a paid model, so a run goes through the spend guard."""

    max_tokens = 1_000

    def __init__(self) -> None:
        super().__init__("claude-haiku-5-5")


@pytest.mark.usefixtures("credentials_found")
def test_a_paid_run_caps_only_spend_since_its_directory_was_created(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An earlier run under the same id, its directory since moved aside, spent more than this
    run's cap; this run is capped on its own spend, resumes included."""
    synthetic_data(monkeypatch)
    repo = frozen_repo(tmp_path, monkeypatch)
    ledger = Ledger(repo / "results" / "ledger.jsonl")
    run_id = "main-claude-haiku-5-5"
    earlier = LedgerEntry(
        id="superseded",
        time="2026-11-26T00:00:00+00:00",
        run_id=run_id,
        model="claude-haiku-5-5",
        input_tokens=0,
        cache_write_tokens=0,
        cache_read_tokens=0,
        output_tokens=0,
        usd=0.9,
    )
    ledger.append(earlier)

    def guard(run_id: str, *, max_usd: float, since: str) -> SpendGuard:
        return SpendGuard(run_id, max_usd=max_usd, repo=repo, since=since)

    def chars(model: str, say: object) -> CharCounter:
        return CharCounter()

    monkeypatch.setattr(cli, "SpendGuard", guard)

    def paid_model(name: str) -> PaidFake:
        return PaidFake()

    def memory_files(root: Path) -> Memories:
        return Memories()

    monkeypatch.setattr(cli, "AnthropicModel", paid_model)
    monkeypatch.setattr(cli, "MemoryFiles", memory_files)
    monkeypatch.setattr(cli, "best_counter", chars)

    def paid_args(cases: int) -> list[str]:
        args = run_args(tmp_path, "--cases", str(cases), "--max-usd", "0.5")
        args[2:5] = ["floor", "--model", "claude-haiku-5-5"]
        return args

    assert main(paid_args(1)) == 0
    said = lines(capsys)
    run_dir = tmp_path / run_id
    first = list(read_traces(run_dir))
    assert len(first) == len(entries()) // 2
    assert "Spent so far: $0.0000 on this run, $0.9000 in the project. Run cap $0.50." in said
    assert any(line.startswith("Not counted against the cap: $0.9000") for line in said)

    # A resume counts the first attempt's spend, and still leaves out the earlier run's.
    own = sum(e.usd for e in ledger.entries() if e.id != earlier.id)
    assert own == pytest.approx(sum(t.usd for t in first)) and own > 0
    assert main(paid_args(2)) == 0
    said = lines(capsys)
    assert f"Spent so far: ${own:.4f} on this run, ${0.9 + own:.4f} in the project." in " ".join(
        said
    )
    assert len(list(read_traces(run_dir))) == len(entries())


def test_a_grid_run_raises_the_billed_failure_not_the_refusal_after_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One question's call times out, which stops the guard; the other question's next call is
    refused before the timeout has made its way out of the first question. The run still raises
    the timeout."""
    guard = SpendGuard("run", max_usd=1, repo=frozen_repo(tmp_path, monkeypatch))
    guard_stopped, refused = threading.Event(), threading.Event()

    def answer(item: GridItem) -> None:
        if item.key == "times-out":
            try:
                with guard.paid_call("claude-haiku-5-5", prompt_tokens=10, max_output_tokens=10):
                    raise TimeoutError("no reply")
            except TimeoutError:
                guard_stopped.set()
                refused.wait(timeout=5)  # still on its way up through the reader
                raise
        guard_stopped.wait(timeout=5)
        try:
            with guard.paid_call("claude-haiku-5-5", prompt_tokens=10, max_output_tokens=10):
                pytest.fail("a call started after a billed failure")
        finally:
            refused.set()

    queue = runner._Queue()  # pyright: ignore[reportPrivateUsage]
    for key in ("times-out", "refused"):
        queue.put(0, GridItem("search", "case", 0, key))
    with pytest.raises(TimeoutError):
        runner._work(queue, answer, concurrency=2, on_error=lambda: None)  # pyright: ignore[reportPrivateUsage]
    assert refused.is_set()
    guard.close()


def test_fake_runs_go_to_an_ignored_directory_by_default() -> None:
    ignored = subprocess.run(
        ["git", "check-ignore", "-q", str(cli.FAKE_RUNS_DIR / "main-fake" / "traces.jsonl")],
        cwd=cli.REPO_ROOT,
        check=False,
    )
    assert ignored.returncode == 0


def test_run_locks_are_ignored() -> None:
    ignored = subprocess.run(
        ["git", "check-ignore", "-q", str(runner.RUNS_DIR / "main-fake" / runner.LOCK)],
        cwd=cli.REPO_ROOT,
        check=False,
    )
    assert ignored.returncode == 0


@pytest.mark.usefixtures("credentials_found")
def test_a_paid_run_refuses_to_start_without_its_memories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    synthetic_data(monkeypatch)

    def chars(model: str, say: object) -> CharCounter:
        return CharCounter()

    monkeypatch.setattr(cli, "best_counter", chars)

    def no_guard(*args: object, **kwargs: object) -> None:
        raise AssertionError("opened a spend guard")

    monkeypatch.setattr(cli, "SpendGuard", no_guard)
    args = run_args(tmp_path, "--cases", "1", "--max-usd", "1")
    args[2:5] = ["summary", "--model", "claude-haiku-5-5"]
    args += ["--memories", str(tmp_path / "no-memories")]
    assert main(args) == 1
    said = lines(capsys)
    assert "produce them before a paid run" in said[-1]
    assert list(read_traces(tmp_path / "main-claude-haiku-5-5")) == []


def test_estimate_prints_the_core_grid_and_its_total(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    second = [replace(e, set="second-model") for e in entries() if e.cycle == 1 and e.key == "q0"]
    monkeypatch.setattr(cli, "practice_cases", lambda: CASES)
    monkeypatch.setattr(cli, "read_manifest", lambda: entries() + second)
    monkeypatch.setattr(cli, "MemoryFiles", lambda: MemoryFiles(tmp_path))
    assert (
        main(["estimate", "--counter", "chars", "--cases", "2", "--runs-dir", str(tmp_path)]) == 0
    )
    said = lines(capsys)
    text = "\n".join(said)
    assert "Main run: 2 cases, high" in text
    assert "Second summary run" in text
    assert "Second-model run: 2 cases, high (claude-sonnet-5-5 prices" in text
    assert said[-1].startswith("Core grid total: ")


@pytest.mark.usefixtures("no_credentials")
def test_estimate_without_credentials_falls_back_to_characters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A keyless clone gets an estimate from `make estimate`, which uses the default counter."""
    monkeypatch.setattr(cli, "practice_cases", lambda: CASES)
    monkeypatch.setattr(cli, "read_manifest", entries)
    monkeypatch.setattr(cli, "MemoryFiles", lambda: MemoryFiles(tmp_path))
    args = ["estimate", "--model", "claude-haiku-5-5", "--cases", "2"]
    assert main(args) == 0
    said = lines(capsys)
    assert said[0] == (
        "Token counting unavailable (no API credentials found); estimating from characters."
    )
    assert f"prompts counted by {CharCounter.name}" in said[1]
    assert any(line.split()[:1] == ["total"] and "$" in line for line in said)


NO_CREDENTIALS_LINE = (
    "error: no Anthropic API credentials found; "
    "set an API key in the environment or run `ant auth login`"
)


@pytest.mark.usefixtures("no_credentials")
def test_a_paid_run_without_credentials_stops_before_doing_anything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def no_work(*args: object, **kwargs: object) -> None:
        raise AssertionError("did work before checking for credentials")

    for name in ("harness_hash", "check_size", "practice_cases", "read_manifest", "best_counter"):
        monkeypatch.setattr(cli, name, no_work)
    args = ["run", "--arms", "floor", "--model", "claude-haiku-5-5", "--cases", "1"]
    args += ["--max-usd", "1", "--runs-dir", str(tmp_path)]
    assert main(args) == 1
    assert lines(capsys) == [f"run: {NO_CREDENTIALS_LINE}"]
    assert list(tmp_path.iterdir()) == []


@pytest.mark.usefixtures("no_credentials")
def test_a_fake_run_needs_no_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    synthetic_data(monkeypatch)
    assert main(run_args(tmp_path, "--cases", "1", "--max-usd", "1")) == 0
    assert lines(capsys)[-1].startswith("Done: ")


@pytest.mark.usefixtures("no_credentials")
def test_estimate_with_the_api_counter_and_no_credentials_stops_before_doing_anything(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def no_work(*args: object, **kwargs: object) -> None:
        raise AssertionError("did work before checking for credentials")

    for name in ("practice_cases", "read_manifest", "MemoryFiles"):
        monkeypatch.setattr(cli, name, no_work)
    assert main(["estimate", "--counter", "api", "--model", "claude-haiku-5-5"]) == 1
    assert lines(capsys) == [f"estimate: {NO_CREDENTIALS_LINE}"]


def core_grid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *extra: str
) -> dict[str, dict[str, int]]:
    """Run the core-grid estimate on the fixture cases; questions per arm in each table."""
    second = [replace(e, set="second-model") for e in entries() if e.cycle == 1 and e.key == "q0"]
    monkeypatch.setattr(cli, "practice_cases", lambda: CASES)
    monkeypatch.setattr(cli, "read_manifest", lambda: entries() + second)
    monkeypatch.setattr(cli, "MemoryFiles", lambda: MemoryFiles(tmp_path / "memories"))
    runs = tmp_path / "runs"
    assert main(["estimate", "--counter", "chars", "--runs-dir", str(runs), *extra]) == 0
    tables: dict[str, dict[str, int]] = {}
    title = ""
    for line in lines(capsys):
        if "prices, prompts counted by" in line:
            title = line.split(":")[0].split(" (")[0]
            tables[title] = {}
        elif title and line.split() and line.split()[0] in (*ARMS, "total"):
            tables[title][line.split()[0]] = int(line.split()[1].replace(",", ""))
    return tables


def saved_run(runs: Path, harness: str, case_id: str) -> None:
    """A saved main run on Haiku with every question of `case_id` traced in every arm."""
    run_dir = runs / "main-claude-haiku-5-5"
    run_dir.mkdir(parents=True)
    info = {
        "run_id": "main-claude-haiku-5-5",
        "model": "claude-haiku-5-5",
        "effort": "high",
        "question_set": "main",
        "harness_hash": harness,
    }
    (run_dir / "run.json").write_text(json.dumps(info), encoding="utf-8")
    traced = [
        make_trace(arm, e.case_id, e.cycle, e.key, e.family, 1.0).to_json()
        for arm in ARMS
        for e in entries()
        if e.case_id == case_id
    ]
    (run_dir / "traces.jsonl").write_text(
        "".join(json.dumps(t) + "\n" for t in traced), encoding="utf-8"
    )


def test_the_core_grid_leaves_out_questions_a_saved_run_already_traced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    whole = core_grid(tmp_path, monkeypatch, capsys, "--cases", "2")
    saved_run(tmp_path / "runs", harness_hash(), "case-a")
    left = core_grid(tmp_path, monkeypatch, capsys, "--cases", "2")
    per_case = whole["Main run"]["floor"] // 2
    assert all(left["Main run"][arm] == per_case for arm in ARMS)
    # The second summary run asks every case again, and the second-model run is its own.
    assert left["Second summary run"] == whole["Second summary run"]
    assert left["Second-model run"] == whole["Second-model run"]


def test_the_core_grid_projects_a_saved_run_made_under_another_harness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    whole = core_grid(tmp_path, monkeypatch, capsys, "--cases", "2")
    saved_run(tmp_path / "runs", "0" * 64, "case-a")
    assert core_grid(tmp_path, monkeypatch, capsys, "--cases", "2") == whole


def test_the_core_grid_sizes_the_second_model_run_on_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tables = core_grid(tmp_path, monkeypatch, capsys, "--cases", "2", "--second-cases", "1")
    whole = core_grid(tmp_path, monkeypatch, capsys, "--cases", "2")
    assert tables["Second-model run"]["total"] * 2 == whole["Second-model run"]["total"]
    assert tables["Main run"] == whole["Main run"]
    assert main(["estimate", "--model", "claude-haiku-5-5", "--second-cases", "1"]) == 1
    assert "--second-cases is for the core grid" in lines(capsys)[-1]


def test_estimate_without_a_model_refuses_run_options(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["estimate", "--arms", "floor"]) == 1
    said = lines(capsys)
    assert "--arms need --model" in said[0]


# The fake model.


def test_the_fake_searches_once_then_answers_in_the_schema_shape() -> None:
    fake = AnsweringFake()
    schema = {"type": "object", "properties": {"Q1": {"type": "array"}}}
    question: list[MessageParam] = [{"role": "user", "content": "q"}]
    searched = fake.complete("s", question, [SEARCH_TOOL], "high", output_schema=schema)
    assert searched.stop_reason == "tool_use"
    [call] = searched.tool_calls
    after: list[MessageParam] = [
        *question,
        {"role": "assistant", "content": searched.content},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": call.id}]},
    ]
    answered = fake.complete("s", after, [SEARCH_TOOL], "high", output_schema=schema)
    assert json.loads(answered.text) == {"Q1": []}
    no_calls = fake.complete("s", question, [SEARCH_TOOL], "high", tool_choice={"type": "none"})
    assert json.loads(no_calls.text) == {"Q1": "NOT_STATED"}


def test_the_fake_writes_a_cached_prefix_once_then_reads_it() -> None:
    fake = AnsweringFake()
    context: MessageParam = {"role": "user", "content": "the whole conversation " * 50}
    first = fake.complete("s", [context, {"role": "user", "content": "a"}], [], "high", [0])
    second = fake.complete("s", [context, {"role": "user", "content": "b"}], [], "high", [0])
    assert first.usage.cache_write > 0 and first.usage.cache_read == 0
    assert second.usage.cache_read == first.usage.cache_write and second.usage.cache_write == 0
    plain = fake.complete("s", [context], [], "high")
    assert plain.usage.cache_write == plain.usage.cache_read == 0


# The whole grid.


@pytest.mark.integration
def test_the_full_grid_runs_against_the_fake(tmp_path: Path) -> None:
    gates = write_gates(tmp_path / "gates.json", passed=True, harness=harness_hash())
    arms: list[Arm] = list(ARMS)
    args = ["run", "--arms", *arms, "--cases", "48", "--model", "fake", "--max-usd", "1"]
    args += ["--runs-dir", str(tmp_path / "runs"), "--gates", str(gates), "--concurrency", "16"]
    assert main(args) == 0
    traces = list(read_traces(tmp_path / "runs" / "main-fake"))
    expected = grid(cli.select(cli.read_manifest(), "main", 48), arms)
    assert len(traces) == len(expected)
    assert {t.question_id for t in traces} == {i.question_id for i in expected}
