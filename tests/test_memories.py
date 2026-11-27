"""The `memories` command saves one file per cycle, skips what is saved, estimates for free and
pays only through the spend guard.

Integration tests: loading a case needs tiktoken's `cl100k_base` file, so these run under
`make verify`. Every model call goes to CompactBench's `MockProvider`; nothing is paid for.
"""

import asyncio
import io
import json
import subprocess
from pathlib import Path
from typing import Any

import anthropic
import httpx2
import pytest
from compactbench.providers import CompletionRequest, CompletionResponse, Provider
from compactbench.providers.mock import MockProvider
from compactbench.rendering import render_turns
from compactbench.runner.estimate import estimate_run
from compactbench.scenarios import expand_suite, get_suite
from compactbench.tokens import count_tokens

from backread_exp import cli, cost
from backread_exp.arms import MemoryFiles
from backread_exp.compact import COMPACTOR_MODEL
from backread_exp.cost import REPO_ROOT, Ledger, spent
from backread_exp.dataset import SUITE, Case, compactbench_turns, load_practice
from backread_exp.memories import (
    COMPACT_OVERHEAD_TOKENS,
    COMPACTOR_TOKENIZER_RATIO,
    MEASURED_OUTPUT_TOKENS,
    command,
    estimate_memories,
    load_artifact,
    produce,
    todo,
)
from backread_exp.sample import ordered_cases

pytestmark = pytest.mark.integration

BUDGET = 1024


def stub_summaries(cycles: range = range(5)) -> list[str]:
    return [f"- case fact from cycle {c}\n- another fact {c}" for c in cycles]


class NoCalls(Provider):
    """Fails the test if any request is made."""

    key = "no-calls"

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        raise AssertionError("no model call was expected")


def first_case() -> Case:
    return ordered_cases(load_practice())[0]


def run(argv: list[str], **kwargs: object) -> tuple[int, str]:
    args = cli.parser().parse_args(["memories", *argv])
    out = io.StringIO()
    status = command(args, out=out, **kwargs)  # pyright: ignore[reportArgumentType]
    return status, out.getvalue()


def produce_case(case: Case, files: MemoryFiles, provider: Provider) -> int:
    item = todo(case, BUDGET, files)
    assert item is not None
    return asyncio.run(produce([item], budget=BUDGET, provider=provider, files=files))


def frozen_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repository whose `plan-frozen` tag is on the commit the spend guard expects."""
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (
        ["init", "-q"],
        ["commit", "-q", "--allow-empty", "-m", "plan"],
        ["tag", "plan-frozen"],
    ):
        subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "-c",
                "user.name=test",
                "-c",
                "user.email=test@example.invalid",
                "-c",
                "commit.gpgsign=false",
                "-c",
                "tag.gpgsign=false",
                "-c",
                "core.hooksPath=/dev/null",
                *args,
            ],
            check=True,
            capture_output=True,
        )
    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    monkeypatch.setattr(cost, "PLAN_FROZEN_AT", head)
    return repo


def test_saves_one_file_per_cycle(tmp_path: Path) -> None:
    case = first_case()
    files = MemoryFiles(tmp_path / "memories")

    saved = produce_case(case, files, MockProvider(responses=stub_summaries()))

    assert saved == 5
    for cycle in range(5):
        path = files.path(case.case_id, BUDGET, cycle)
        assert path == tmp_path / "memories" / "1024" / case.case_id / f"{cycle}.json"
        record = json.loads(path.read_text())
        assert record["case_id"] == case.case_id
        assert record["cycle"] == cycle
        assert record["budget"] == BUDGET
        assert record["model"] == COMPACTOR_MODEL
        assert f"case fact from cycle {cycle}" in record["text"]
        assert 0 < record["tokens"] <= BUDGET
        assert record["usage"]["input"] > 0
        assert record["usage"]["output"] > 0
        assert set(record["usage"]) == {"input", "cache_write", "cache_read", "output"}
        # The arms read the same file.
        assert files.memory(case.case_id, BUDGET, cycle) == record["text"]
        assert f"case fact from cycle {cycle}" in load_artifact(path).summary_text


def test_a_rerun_is_a_no_op(tmp_path: Path) -> None:
    case = first_case()
    files = MemoryFiles(tmp_path / "memories")
    produce_case(case, files, MockProvider(responses=stub_summaries()))
    before = {p: p.read_bytes() for p in files.root.rglob("*.json")}

    status, out = run(
        ["--cases", "1", "--budget", "1024", "--max-usd", "1"],
        files=files,
        provider_factory=NoCalls,
        repo=tmp_path / "no-repo",
    )

    assert status == 0
    assert "compactor calls: 0" in out
    assert todo(case, BUDGET, files) is None
    assert {p: p.read_bytes() for p in files.root.rglob("*.json")} == before


def test_an_interrupted_case_resumes_at_its_first_missing_cycle(tmp_path: Path) -> None:
    case = first_case()
    whole = MemoryFiles(tmp_path / "whole")
    produce_case(case, whole, MockProvider(responses=stub_summaries()))
    resumed = MemoryFiles(tmp_path / "resumed")
    produce_case(case, resumed, MockProvider(responses=stub_summaries()))
    for cycle in (3, 4):
        resumed.path(case.case_id, BUDGET, cycle).unlink()

    item = todo(case, BUDGET, resumed)
    assert item is not None
    assert item.start == 3
    assert item.previous == load_artifact(resumed.path(case.case_id, BUDGET, 2))
    provider = MockProvider(responses=stub_summaries(range(3, 5)))
    assert produce_case(case, resumed, provider) == 2

    assert len(provider.calls) == 2
    assert "case fact from cycle 2" in provider.calls[0].prompt
    for cycle in range(5):
        assert (
            resumed.path(case.case_id, BUDGET, cycle).read_bytes()
            == whole.path(case.case_id, BUDGET, cycle).read_bytes()
        )


def test_estimate_calls_nothing_and_prints_dollars(tmp_path: Path) -> None:
    files = MemoryFiles(tmp_path / "memories")

    status, out = run(
        ["--cases", "2", "--budget", "4096", "--estimate"],
        files=files,
        provider_factory=NoCalls,
        repo=tmp_path / "no-repo",
    )

    assert status == 0
    assert "compactor calls: 10" in out
    assert "$" in out
    assert not files.root.exists()


def test_estimate_counts_only_memories_still_to_make(tmp_path: Path) -> None:
    case = first_case()
    files = MemoryFiles(tmp_path / "memories")
    produce_case(case, files, MockProvider(responses=stub_summaries()))
    files.path(case.case_id, BUDGET, 4).unlink()

    _, out = run(["--cases", "2", "--budget", "1024", "--estimate"], files=files)

    assert "cases: 2 (2 with memories to make)   compactor calls: 6" in out


@pytest.mark.parametrize("budget", [1024, 4096])
def test_estimate_reads_compactbenchs_prompts_and_writes_the_measured_output(budget: int) -> None:
    cases = load_practice()[:2]
    todos = [
        item for case in cases if (item := todo(case, budget, MemoryFiles(Path("/nonexistent"))))
    ]
    ours = estimate_memories(todos, budget)

    theirs = estimate_run(
        expand_suite(get_suite(SUITE))[:2],
        provider_key="anthropic",
        model=COMPACTOR_MODEL,
        reader_provider_key="anthropic",
        reader_model=COMPACTOR_MODEL,
        budget_tokens=budget,
        controls=False,
    ).compactor

    assert ours.requests == theirs.calls == 10
    assert ours.input == pytest.approx(theirs.input_tokens * COMPACTOR_TOKENIZER_RATIO)
    assert ours.output == 10 * MEASURED_OUTPUT_TOKENS[budget]
    assert ours.usd > 0


PILOT_MEMORIES = REPO_ROOT / "data" / "memories"


def pilot_records(budget: int) -> list[dict[str, Any]]:
    paths = sorted((PILOT_MEMORIES / str(budget)).glob("*/*.json"))
    assert len(paths) == 15
    return [json.loads(path.read_text(encoding="utf-8")) for path in paths]


@pytest.mark.parametrize("budget", [1024, 4096])
def test_measured_sizes_are_the_pilots(budget: int) -> None:
    """The constants are the committed pilot memories' mean output and input ratio."""
    records = pilot_records(budget)
    outputs = [record["usage"]["output"] for record in records]
    assert MEASURED_OUTPUT_TOKENS[budget] == round(sum(outputs) / len(outputs))

    cases = {case.case_id: case for case in load_practice()}
    projected = billed = 0
    for budget_ in (1024, 4096):
        for record in pilot_records(budget_):
            cycle: int = record["cycle"]
            turns = cases[str(record["case_id"])].cycles[cycle].turns
            summary = budget_ if cycle > 0 else 0
            projected += (
                count_tokens(render_turns(compactbench_turns(turns)))
                + summary
                + COMPACT_OVERHEAD_TOKENS
            )
            billed += record["usage"]["input"]
    assert round(billed / projected, 2) == COMPACTOR_TOKENIZER_RATIO


@pytest.mark.parametrize("budget", [1024, 4096])
def test_estimate_matches_what_the_pilot_spent(budget: int) -> None:
    """Estimated from scratch, the pilot's 3 cases come within 10% of their ledger spend."""
    nothing = MemoryFiles(Path("/nonexistent"))
    todos = [
        item
        for case in ordered_cases(load_practice())[:3]
        if (item := todo(case, budget, nothing)) is not None
    ]
    projected = estimate_memories(todos, budget)

    ledger = Ledger(REPO_ROOT / "results" / "ledger.jsonl").entries()
    actual = spent(ledger, f"memories-{budget}-3-cases")

    assert actual > 0
    assert projected.usd == pytest.approx(actual, rel=0.10)


def test_paid_calls_go_through_the_spend_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = frozen_repo(tmp_path, monkeypatch)
    files = MemoryFiles(tmp_path / "memories")
    case = first_case()

    status, out = run(
        ["--cases", "1", "--budget", "1024", "--max-usd", "1"],
        files=files,
        provider_factory=lambda: MockProvider(responses=stub_summaries()),
        repo=repo,
    )

    assert status == 0, out
    assert "Saved 5 memories." in out
    entries = Ledger(repo / "results" / "ledger.jsonl").entries()
    assert len(entries) == 5
    assert {e.run_id for e in entries} == {"memories-1024-1-cases"}
    assert all(e.model == COMPACTOR_MODEL and e.usd > 0 for e in entries)
    saved = [json.loads(files.path(case.case_id, BUDGET, c).read_text()) for c in range(5)]
    assert [e.input_tokens for e in entries] == [m["usage"]["input"] for m in saved]


def test_the_run_cap_stops_before_any_call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = frozen_repo(tmp_path, monkeypatch)
    files = MemoryFiles(tmp_path / "memories")

    status, _ = run(
        ["--cases", "1", "--budget", "1024", "--max-usd", "0.0001"],
        files=files,
        provider_factory=NoCalls,
        repo=repo,
    )

    assert status == 1
    assert not files.root.exists()
    assert Ledger(repo / "results" / "ledger.jsonl").entries() == []


def test_paid_calls_need_the_plan_frozen_tag(tmp_path: Path) -> None:
    files = MemoryFiles(tmp_path / "memories")

    status, _ = run(
        ["--cases", "1", "--budget", "1024", "--max-usd", "1"],
        files=files,
        provider_factory=NoCalls,
        repo=tmp_path,
    )

    assert status == 1
    assert not files.root.exists()


def test_a_paid_run_needs_max_usd(tmp_path: Path) -> None:
    status, _ = run(
        ["--cases", "1", "--budget", "1024"], files=MemoryFiles(tmp_path), provider_factory=NoCalls
    )

    assert status == 2


class FailsWhileAnotherCallIsInFlight(Provider):
    """The first call fails once the second has started; the second finishes after that."""

    key = "fails-while-another-is-in-flight"

    def __init__(self) -> None:
        self.calls = 0
        self.second_started = asyncio.Event()
        self.first_failed = asyncio.Event()

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        self.calls += 1
        if self.calls == 1:
            await self.second_started.wait()
            self.first_failed.set()
            raise RuntimeError("the first call failed")
        if self.calls == 2:
            self.second_started.set()
            await self.first_failed.wait()
        return CompletionResponse(
            text="- a fact", prompt_tokens=10, completion_tokens=5, model=request.model
        )


def test_an_error_lets_calls_in_flight_finish_and_starts_no_more(tmp_path: Path) -> None:
    first, second = ordered_cases(load_practice())[:2]
    files = MemoryFiles(tmp_path / "memories")
    items = [todo(case, BUDGET, files) for case in (first, second)]
    provider = FailsWhileAnotherCallIsInFlight()

    with pytest.raises(RuntimeError, match="the first call failed"):
        asyncio.run(
            produce(
                [item for item in items if item],
                budget=BUDGET,
                provider=provider,
                files=files,
                concurrency=2,
            )
        )

    # The second case's call was in flight: its memory is kept, and nothing after it is asked.
    assert provider.calls == 2
    assert files.path(second.case_id, BUDGET, 0).exists()
    assert not files.path(second.case_id, BUDGET, 1).exists()
    assert not files.path(first.case_id, BUDGET, 0).exists()


class RejectedWhileAnotherWaits(Provider):
    """The first call is rejected unbilled after a pause, long enough for a second call to find
    no room beside it under a tight cap and wait. Any other call answers."""

    key = "rejected-while-another-waits"

    def __init__(self) -> None:
        self.calls = 0

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        self.calls += 1
        if self.calls == 1:
            await asyncio.sleep(0.1)
            http_request = httpx2.Request("POST", "https://api.invalid/v1/messages")
            response = httpx2.Response(400, request=http_request)
            raise anthropic.BadRequestError("rejected", response=response, body=None)
        return CompletionResponse(
            text="- a fact", prompt_tokens=10, completion_tokens=5, model=request.model
        )


def test_a_call_waiting_for_room_does_not_start_after_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rejected call was never billed, so its room is freed; the waiting call must still not
    start, because the run has stopped."""
    repo = frozen_repo(tmp_path, monkeypatch)
    provider = RejectedWhileAnotherWaits()

    with pytest.raises(anthropic.BadRequestError):
        run(
            ["--cases", "2", "--budget", "1024", "--max-usd", "0.02", "--concurrency", "2"],
            files=MemoryFiles(tmp_path / "memories"),
            provider_factory=lambda: provider,
            repo=repo,
        )

    assert provider.calls == 1
    assert Ledger(repo / "results" / "ledger.jsonl").entries() == []


def test_the_estimate_names_saved_cycles_that_are_made_again(tmp_path: Path) -> None:
    case = first_case()
    files = MemoryFiles(tmp_path / "memories")
    produce_case(case, files, MockProvider(responses=stub_summaries()))
    files.path(case.case_id, BUDGET, 2).unlink()

    item = todo(case, BUDGET, files)
    _, out = run(["--cases", "1", "--budget", "1024", "--estimate"], files=files)

    assert item is not None
    assert (item.start, item.remade) == (2, (3, 4))
    assert f"{case.case_id}: cycle 2 is missing, so saved cycles 3, 4 are made again" in out
