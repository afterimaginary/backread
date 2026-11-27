"""Prices, the ledger, the spend guard and the estimator. No model is called."""

import argparse
import asyncio
import inspect
import json
import runpy
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
import pytest
from compactbench.providers import (
    AnthropicProvider,
    CompletionRequest,
    CompletionResponse,
    Provider,
)
from compactbench.providers.errors import ProviderResponseError
from compactbench.providers.mock import MockProvider
from compactbench.tokens import count_tokens

from backread_exp import cost
from backread_exp.cost import (
    ARMS,
    PLAN_FROZEN_AT,
    PROJECT_CAP_USD,
    REQUEST_OVERHEAD_TOKENS,
    Assumptions,
    BoundExceededError,
    CallsInFlightError,
    GuardedModel,
    GuardedProvider,
    Ledger,
    LedgerEntry,
    LedgerError,
    PaidRunInProgressError,
    PlanNotFrozenError,
    RunStoppedError,
    SpendCapError,
    SpendError,
    SpendGuard,
    Tokens,
    UnpricedModelError,
    add_max_usd_argument,
    assumed_question,
    cost_usd,
    estimate,
    plan_is_frozen,
    prompt_tokens_close_bound,
    prompt_tokens_upper_bound,
    worst_case_usd,
)
from backread_exp.model import FakeModel, Reply, Usage, text_reply, tool_call_reply

ROOT = Path(__file__).resolve().parents[1]
HAIKU = "claude-haiku-5-5"
SONNET = "claude-sonnet-5-5"


def git(repo: Path, *args: str) -> None:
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


@pytest.fixture
def unfrozen_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "commit", "-q", "--allow-empty", "-m", "plan")
    return repo


def pin_plan_frozen_at_head(repo: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """Make `repo`'s HEAD the commit `plan-frozen` must point at, and return it."""
    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    monkeypatch.setattr(cost, "PLAN_FROZEN_AT", head)
    return head


@pytest.fixture
def frozen_repo(unfrozen_repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    pin_plan_frozen_at_head(unfrozen_repo, monkeypatch)
    git(unfrozen_repo, "tag", "plan-frozen")
    return unfrozen_repo


@pytest.fixture
def ledger(tmp_path: Path) -> Ledger:
    return Ledger(tmp_path / "results" / "ledger.jsonl")


def entry(run_id: str, usd: float, time: str = "2026-11-26T00:00:00+00:00") -> LedgerEntry:
    return LedgerEntry(
        id=uuid.uuid4().hex,
        time=time,
        run_id=run_id,
        model=HAIKU,
        input_tokens=0,
        cache_write_tokens=0,
        cache_read_tokens=0,
        output_tokens=0,
        usd=usd,
    )


# Prices.


def test_haiku_standard_tier() -> None:
    usage = Tokens(input=10_000, output=1_000)
    assert cost_usd(HAIKU, usage) == pytest.approx(10_000 * 0.10e-6 + 1_000 * 0.50e-6)


@pytest.mark.parametrize(
    ("prompt", "rates"),
    [
        (99_999, (0.10, 0.50)),
        (100_000, (0.10, 0.50)),
        (100_001, (0.50, 2.50)),
        (400_000, (0.50, 2.50)),
    ],
)
def test_haiku_tier_switches_above_100k_prompt_tokens(
    prompt: int, rates: tuple[float, float]
) -> None:
    input_rate, output_rate = rates
    usage = Tokens(input=prompt, output=2_000)
    assert cost_usd(HAIKU, usage) == pytest.approx(
        (prompt * input_rate + 2_000 * output_rate) / 1e6
    )


def test_haiku_tier_counts_cached_tokens_in_the_prompt() -> None:
    """60k cached plus 50k uncached is a 110k prompt: every token pays the higher prices."""
    usage = Tokens(input=50_000, cache_read=60_000, output=100)
    expected = (50_000 * 0.50 + 60_000 * 0.05 + 100 * 2.50) / 1e6
    assert cost_usd(HAIKU, usage) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("model", "write_rate", "read_rate"),
    [(HAIKU, 0.125, 0.01), (SONNET, 2.50, 0.10)],
)
def test_cached_pricing(model: str, write_rate: float, read_rate: float) -> None:
    usage = Tokens(input=1_000, cache_write=20_000, cache_read=40_000, output=500)
    input_rate, output_rate = {HAIKU: (0.10, 0.50), SONNET: (2.00, 10.00)}[model]
    expected = (
        1_000 * input_rate + 20_000 * write_rate + 40_000 * read_rate + 500 * output_rate
    ) / 1e6
    assert cost_usd(model, usage) == pytest.approx(expected)


def test_sonnet_has_one_tier() -> None:
    small = cost_usd(SONNET, Tokens(input=1_000)) / 1_000
    large = cost_usd(SONNET, Tokens(input=500_000)) / 500_000
    assert small == pytest.approx(large) == pytest.approx(2.00e-6)


def test_unpriced_model_is_refused() -> None:
    with pytest.raises(UnpricedModelError):
        cost_usd("claude-opus-5-5", Tokens(input=1))


@pytest.mark.parametrize("model", [HAIKU, SONNET])
@pytest.mark.parametrize("prompt", [5_000, 100_000, 100_001, 300_000])
def test_worst_case_bounds_every_split_of_the_prompt(model: str, prompt: int) -> None:
    worst = worst_case_usd(model, prompt_tokens=prompt, max_output_tokens=16_000)
    splits = [
        Tokens(input=prompt, output=16_000),
        Tokens(cache_write=prompt, output=16_000),
        Tokens(cache_read=prompt, output=16_000),
        Tokens(input=prompt // 3, cache_write=prompt // 3, cache_read=prompt // 3, output=16_000),
    ]
    assert all(cost_usd(model, usage) <= worst for usage in splits)


# The ledger.


def test_ledger_round_trip(ledger: Ledger) -> None:
    assert ledger.entries() == []
    ledger.append(entry("a", 0.25))
    ledger.append(entry("b", 0.5))
    assert [e.run_id for e in ledger.entries()] == ["a", "b"]


def test_ledger_lines_hold_only_usage_and_cost(ledger: Ledger) -> None:
    ledger.append(entry("a", 0.25))
    (line,) = ledger.path.read_text().splitlines()
    assert set(json.loads(line)) == {
        "id",
        "time",
        "run_id",
        "model",
        "input_tokens",
        "cache_write_tokens",
        "cache_read_tokens",
        "output_tokens",
        "usd",
        "upper_bound",
    }


def test_a_broken_ledger_line_stops_everything(ledger: Ledger, frozen_repo: Path) -> None:
    ledger.append(entry("a", 0.25))
    with ledger.path.open("a") as file:
        file.write('{"run_id": "a", "us')
    with pytest.raises(LedgerError, match=r"ledger.jsonl:2"):
        SpendGuard("a", max_usd=1, ledger=ledger, repo=frozen_repo)


def test_a_ledger_time_without_a_zone_stops_everything(ledger: Ledger, frozen_repo: Path) -> None:
    ledger.append(entry("a", 0.25, time="2026-11-26T00:00:00"))
    with pytest.raises(LedgerError, match=r"ledger.jsonl:1.*no time zone"):
        SpendGuard("a", max_usd=1, ledger=ledger, repo=frozen_repo)


# The plan-frozen tag.


def test_paid_calls_are_refused_without_the_plan_frozen_tag(
    unfrozen_repo: Path, ledger: Ledger
) -> None:
    assert not plan_is_frozen(unfrozen_repo)
    with pytest.raises(PlanNotFrozenError):
        SpendGuard("run", max_usd=10, ledger=ledger, repo=unfrozen_repo)
    assert not ledger.path.exists()


def test_paid_calls_are_refused_outside_a_repository(tmp_path: Path, ledger: Ledger) -> None:
    with pytest.raises(PlanNotFrozenError):
        SpendGuard("run", max_usd=10, ledger=ledger, repo=tmp_path)


def test_an_annotated_tag_counts(unfrozen_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pin_plan_frozen_at_head(unfrozen_repo, monkeypatch)
    git(unfrozen_repo, "tag", "-a", "plan-frozen", "-m", "freeze")
    assert plan_is_frozen(unfrozen_repo)


def test_a_branch_named_like_the_tag_does_not_count(
    unfrozen_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pin_plan_frozen_at_head(unfrozen_repo, monkeypatch)
    git(unfrozen_repo, "branch", "plan-frozen")
    assert not plan_is_frozen(unfrozen_repo)


def test_paid_calls_are_refused_once_the_tag_moves(frozen_repo: Path, ledger: Ledger) -> None:
    git(frozen_repo, "commit", "-q", "--allow-empty", "-m", "edit the plan")
    git(frozen_repo, "tag", "-f", "plan-frozen")
    assert not plan_is_frozen(frozen_repo)
    with pytest.raises(PlanNotFrozenError, match="missing or not at"):
        SpendGuard("run", max_usd=10, ledger=ledger, repo=frozen_repo)
    assert not ledger.path.exists()


def test_a_tag_on_another_commit_does_not_count(unfrozen_repo: Path) -> None:
    # The fixture's commit is not the real repository's freeze commit.
    git(unfrozen_repo, "tag", "plan-frozen")
    assert not plan_is_frozen(unfrozen_repo)


def test_the_guard_and_the_freeze_check_pin_the_same_commit() -> None:
    script = runpy.run_path(str(ROOT / "scripts" / "check_plan_frozen.py"))
    assert script["FROZEN_AT"] == PLAN_FROZEN_AT


def test_the_tag_allows_paid_calls(frozen_repo: Path, ledger: Ledger) -> None:
    assert plan_is_frozen(frozen_repo)
    guard = SpendGuard("run", max_usd=10, ledger=ledger, repo=frozen_repo)
    with guard.paid_call(HAIKU, prompt_tokens=1_000, max_output_tokens=1_000) as call:
        call.record(Tokens(input=1_000, output=100))
    assert len(ledger.entries()) == 1


# The caps.

CALL = Tokens(input=20_000, output=2_000)
"""A request costing $0.003 on Haiku."""


def run_until_refused(guard: SpendGuard, calls: int) -> int:
    """Make up to `calls` paid calls of `CALL`, the way a run would; return how many were made."""
    made = 0
    for _ in range(calls):
        with guard.paid_call(HAIKU, prompt_tokens=20_000, max_output_tokens=2_000) as call:
            made += 1  # the model call happens here
            call.record(CALL)
    return made


def test_the_run_cap_stops_a_run_part_way_and_leaves_the_ledger_consistent(
    frozen_repo: Path, ledger: Ledger
) -> None:
    per_call = cost_usd(HAIKU, CALL)
    worst = worst_case_usd(HAIKU, prompt_tokens=20_000, max_output_tokens=2_000)
    guard = SpendGuard("pilot", max_usd=0.05, ledger=ledger, repo=frozen_repo)

    made = 0
    with pytest.raises(SpendCapError, match="run cap"):
        for _ in range(100):
            with guard.paid_call(HAIKU, prompt_tokens=20_000, max_output_tokens=2_000) as call:
                made += 1
                call.record(CALL)

    # Stopped part way, before a call whose worst case could pass the cap.
    assert 0 < made < 100
    assert made * per_call + worst > 0.05 >= (made - 1) * per_call + worst
    # One whole line per call made, and the totals agree with the file.
    entries = ledger.entries()
    assert len(entries) == made
    assert len(ledger.path.read_text().splitlines()) == made
    assert sum(e.usd for e in entries) == pytest.approx(guard.run_spent)
    assert guard.shared_ledger.entries() == entries
    assert guard.run_spent <= 0.05
    # A fresh guard for the same run sees the same spend and refuses at once.
    guard.close()
    again = SpendGuard("pilot", max_usd=0.05, ledger=ledger, repo=frozen_repo)
    assert again.run_spent == pytest.approx(guard.run_spent)
    assert again.project_spent == pytest.approx(guard.project_spent)
    with pytest.raises(SpendCapError):
        run_until_refused(again, 1)


def test_the_run_cap_leaves_out_spend_under_the_run_id_from_before_since(
    frozen_repo: Path, ledger: Ledger
) -> None:
    """A superseded run spent under the same id before this run's directory was created."""
    ledger.append(entry("pilot", 0.04, time="2026-11-26T00:59:59+00:00"))
    ledger.append(entry("pilot", 0.003, time="2026-11-26T01:00:00+00:00"))  # this run's own
    ledger.append(entry("other", 0.5, time="2026-11-26T02:00:00+00:00"))
    since = "2026-11-26T02:00:00+01:00"  # the same moment as 01:00 UTC

    guard = SpendGuard("pilot", max_usd=0.05, ledger=ledger, repo=frozen_repo, since=since)
    assert guard.run_spent == pytest.approx(0.003)
    assert guard.earlier_spent == pytest.approx(0.04)
    assert guard.project_spent == pytest.approx(0.543)
    # Room for calls the earlier $0.04 would have refused.
    assert run_until_refused(guard, 2) == 2
    guard.close()

    everything = SpendGuard("pilot", max_usd=0.05, ledger=ledger, repo=frozen_repo)
    assert everything.run_spent == pytest.approx(0.043 + 2 * cost_usd(HAIKU, CALL))
    assert everything.earlier_spent == 0
    everything.close()


def test_since_must_name_its_zone(frozen_repo: Path, ledger: Ledger) -> None:
    with pytest.raises(ValueError, match="no time zone"):
        SpendGuard("run", max_usd=1, ledger=ledger, repo=frozen_repo, since="2026-11-26T00:00:00")
    SpendGuard("run", max_usd=1, ledger=ledger, repo=frozen_repo).close()  # the lock is free


def test_the_project_cap_counts_every_run(frozen_repo: Path, ledger: Ledger) -> None:
    ledger.append(entry("earlier", PROJECT_CAP_USD - 0.01))
    guard = SpendGuard("next", max_usd=50, ledger=ledger, repo=frozen_repo)
    assert guard.run_spent == 0
    with pytest.raises(SpendCapError, match="project cap"):
        run_until_refused(guard, 100)
    assert len(ledger.entries()) > 1
    assert sum(e.usd for e in ledger.entries()) <= PROJECT_CAP_USD


def test_the_project_cap_is_a_constant_no_flag_can_raise(frozen_repo: Path, ledger: Ledger) -> None:
    assert PROJECT_CAP_USD == 100.0
    # Nothing that builds a guard takes the project cap.
    assert set(inspect.signature(SpendGuard).parameters) == {
        "run_id",
        "max_usd",
        "ledger",
        "repo",
        "since",
    }
    parser = argparse.ArgumentParser()
    add_max_usd_argument(parser)
    with pytest.raises(SystemExit):
        parser.parse_args(["--max-usd", "1", "--project-cap", "1000"])
    # A run cap above the project cap still stops at the project cap.
    args = parser.parse_args(["--max-usd", "1000"])
    ledger.append(entry("earlier", PROJECT_CAP_USD - 0.01))
    guard = SpendGuard("big", max_usd=args.max_usd, ledger=ledger, repo=frozen_repo)
    with pytest.raises(SpendCapError, match="project cap"):
        run_until_refused(guard, 100)


def test_max_usd_is_required_and_positive() -> None:
    parser = argparse.ArgumentParser()
    add_max_usd_argument(parser)
    assert parser.parse_args(["--max-usd", "2.5"]).max_usd == 2.5
    for argv in (
        [],
        ["--max-usd", "0"],
        ["--max-usd", "-1"],
        ["--max-usd", "nan"],
        ["--max-usd", "inf"],
    ):
        with pytest.raises(SystemExit):
            parser.parse_args(argv)


def test_calls_in_flight_count_against_the_cap(frozen_repo: Path, ledger: Ledger) -> None:
    worst = worst_case_usd(HAIKU, prompt_tokens=20_000, max_output_tokens=2_000)
    guard = SpendGuard("run", max_usd=worst * 1.5, ledger=ledger, repo=frozen_repo)
    with guard.paid_call(HAIKU, prompt_tokens=20_000, max_output_tokens=2_000) as first:
        with (
            pytest.raises(SpendCapError),
            guard.paid_call(HAIKU, prompt_tokens=20_000, max_output_tokens=2_000),
        ):
            pytest.fail("the second call should not be allowed")
        first.record(CALL)


def test_a_call_that_fits_once_others_land_is_told_so(frozen_repo: Path, ledger: Ledger) -> None:
    worst = worst_case_usd(HAIKU, prompt_tokens=20_000, max_output_tokens=2_000)
    # Room for one call recorded and one in flight, but not two in flight.
    cap = cost_usd(HAIKU, CALL) + worst * 1.01
    assert 2 * worst > cap
    guard = SpendGuard("run", max_usd=cap, ledger=ledger, repo=frozen_repo)
    with guard.paid_call(HAIKU, prompt_tokens=20_000, max_output_tokens=2_000) as first:
        with (
            pytest.raises(CallsInFlightError, match="in flight"),
            guard.paid_call(HAIKU, prompt_tokens=20_000, max_output_tokens=2_000),
        ):
            pytest.fail("the second call should not be allowed")
        first.record(CALL)
    # Once the first is recorded the second fits.
    assert run_until_refused(guard, 1) == 1


def test_a_call_too_big_for_the_cap_on_its_own_is_not_told_to_wait(
    frozen_repo: Path, ledger: Ledger
) -> None:
    worst = worst_case_usd(HAIKU, prompt_tokens=20_000, max_output_tokens=2_000)
    guard = SpendGuard("run", max_usd=worst * 1.5, ledger=ledger, repo=frozen_repo)
    run_until_refused(guard, 1)
    with guard.paid_call(HAIKU, prompt_tokens=1_000, max_output_tokens=100) as small:
        with pytest.raises(SpendCapError, match="run cap") as refused:
            run_until_refused(guard, 1)
        assert not isinstance(refused.value, CallsInFlightError)
        small.record(Tokens(input=1_000, output=100))


def test_the_project_cap_holds_each_call_at_its_certain_bound(
    frozen_repo: Path, ledger: Ledger
) -> None:
    close = worst_case_usd(HAIKU, prompt_tokens=20_000, max_output_tokens=2_000)
    certain = worst_case_usd(HAIKU, prompt_tokens=60_000, max_output_tokens=2_000)
    ledger.append(entry("earlier", PROJECT_CAP_USD - (close + certain) / 2))
    guard = SpendGuard("next", max_usd=1, ledger=ledger, repo=frozen_repo)
    # The close bound alone would fit under the project cap; the certain one doesn't.
    with (
        pytest.raises(SpendCapError, match="project cap"),
        guard.paid_call(
            HAIKU, prompt_tokens=20_000, max_output_tokens=2_000, certain_prompt_tokens=60_000
        ),
    ):
        pytest.fail("the call should not be allowed")
    assert run_until_refused(guard, 1) == 1


def test_a_failed_call_counts_its_certain_worst_case(frozen_repo: Path, ledger: Ledger) -> None:
    guard = SpendGuard("run", max_usd=1, ledger=ledger, repo=frozen_repo)
    with (
        pytest.raises(TimeoutError),
        guard.paid_call(
            HAIKU, prompt_tokens=20_000, max_output_tokens=2_000, certain_prompt_tokens=60_000
        ),
    ):
        raise TimeoutError("no reply")
    (failed,) = ledger.entries()
    assert failed.usd == pytest.approx(
        worst_case_usd(HAIKU, prompt_tokens=60_000, max_output_tokens=2_000)
    )


def test_a_prompt_over_its_bound_stops_the_guard_even_when_cheap(
    frozen_repo: Path, ledger: Ledger
) -> None:
    guard = SpendGuard("run", max_usd=1, ledger=ledger, repo=frozen_repo)
    with guard.paid_call(HAIKU, prompt_tokens=1_000, max_output_tokens=16_000) as call:
        # Far under the call's worst case in dollars, but over its prompt bound.
        call.record(Tokens(input=1_500, output=10))
    with pytest.raises(BoundExceededError, match="1,500 prompt tokens"):
        run_until_refused(guard, 1)


def test_a_stopped_guard_refuses_every_call(frozen_repo: Path, ledger: Ledger) -> None:
    guard = SpendGuard("run", max_usd=1, ledger=ledger, repo=frozen_repo)
    guard.stop("a case failed")
    guard.stop("a later reason is ignored")
    with pytest.raises(RunStoppedError, match="a case failed"):
        run_until_refused(guard, 1)
    assert ledger.entries() == []


def test_a_call_over_its_bound_stops_the_guard(frozen_repo: Path, ledger: Ledger) -> None:
    guard = SpendGuard("run", max_usd=1, ledger=ledger, repo=frozen_repo)
    with guard.paid_call(HAIKU, prompt_tokens=1_000, max_output_tokens=1_000) as call:
        call.record(Tokens(input=50_000, output=1_000))
    # The real cost is what is recorded.
    (recorded,) = ledger.entries()
    assert recorded.usd == pytest.approx(cost_usd(HAIKU, Tokens(input=50_000, output=1_000)))
    with pytest.raises(BoundExceededError, match="prompt bound was too low"):
        run_until_refused(guard, 1)
    assert len(ledger.entries()) == 1


def test_a_failed_call_counts_its_worst_case(frozen_repo: Path, ledger: Ledger) -> None:
    """A call that raises may still have been billed, so its worst case stays spent."""
    worst = worst_case_usd(HAIKU, prompt_tokens=20_000, max_output_tokens=2_000)
    guard = SpendGuard("run", max_usd=1, ledger=ledger, repo=frozen_repo)
    with (
        pytest.raises(TimeoutError),
        guard.paid_call(HAIKU, prompt_tokens=20_000, max_output_tokens=2_000),
    ):
        raise TimeoutError("no reply")
    (failed,) = ledger.entries()
    assert failed.upper_bound
    assert failed.usd == pytest.approx(worst)
    assert guard.run_spent == pytest.approx(worst)


def test_a_billed_failure_stops_the_guard(frozen_repo: Path, ledger: Ledger) -> None:
    guard = SpendGuard("run", max_usd=1, ledger=ledger, repo=frozen_repo)
    with (
        pytest.raises(TimeoutError),
        guard.paid_call(HAIKU, prompt_tokens=1_000, max_output_tokens=1_000),
    ):
        raise TimeoutError("no reply")
    with pytest.raises(RunStoppedError, match="may have been billed"):
        run_until_refused(guard, 1)
    assert len(ledger.entries()) == 1


def test_an_unbilled_failure_leaves_the_guard_running(frozen_repo: Path, ledger: Ledger) -> None:
    guard = SpendGuard("run", max_usd=1, ledger=ledger, repo=frozen_repo)
    with (
        pytest.raises(anthropic.APIStatusError),
        guard.paid_call(HAIKU, prompt_tokens=1_000, max_output_tokens=1_000),
    ):
        raise status_error(500)
    assert run_until_refused(guard, 1) == 1


def test_a_call_must_be_recorded(frozen_repo: Path, ledger: Ledger) -> None:
    guard = SpendGuard("run", max_usd=1, ledger=ledger, repo=frozen_repo)
    with (
        pytest.raises(RuntimeError, match="without being recorded"),
        guard.paid_call(HAIKU, prompt_tokens=1_000, max_output_tokens=1_000),
    ):
        pass
    # An unrecorded call may have been billed, so the guard stops.
    with pytest.raises(RunStoppedError):
        run_until_refused(guard, 1)
    assert [e.upper_bound for e in ledger.entries()] == [True]


def test_a_call_is_recorded_once(frozen_repo: Path, ledger: Ledger) -> None:
    guard = SpendGuard("run", max_usd=1, ledger=ledger, repo=frozen_repo)
    with (
        pytest.raises(RuntimeError, match="record a call once"),
        guard.paid_call(HAIKU, prompt_tokens=1_000, max_output_tokens=1_000) as call,
    ):
        call.record(Tokens(input=1_000))
        call.record(Tokens(input=1_000))
    assert [e.upper_bound for e in ledger.entries()] == [False]


def test_unpriced_models_are_refused_before_the_call(frozen_repo: Path, ledger: Ledger) -> None:
    guard = SpendGuard("run", max_usd=1, ledger=ledger, repo=frozen_repo)
    with (
        pytest.raises(UnpricedModelError),
        guard.paid_call("claude-opus-5-5", prompt_tokens=1_000, max_output_tokens=1_000),
    ):
        pytest.fail("the call should not be allowed")


# One ledger and one paid run per machine.


def test_only_one_paid_run_at_a_time(frozen_repo: Path, ledger: Ledger) -> None:
    first = SpendGuard("one", max_usd=1, ledger=ledger, repo=frozen_repo)
    with pytest.raises(PaidRunInProgressError):
        SpendGuard("two", max_usd=1, ledger=ledger, repo=frozen_repo)
    first.close()
    with SpendGuard("two", max_usd=1, ledger=ledger, repo=frozen_repo) as second:
        assert run_until_refused(second, 1) == 1
    with pytest.raises(SpendError, match="closed"):
        run_until_refused(second, 1)


def test_spend_in_another_worktree_counts_before_it_is_merged(
    frozen_repo: Path, tmp_path: Path
) -> None:
    worktree = tmp_path / "worktree"
    git(frozen_repo, "worktree", "add", "-q", str(worktree))
    with SpendGuard(
        "pilot", max_usd=1, ledger=Ledger(worktree / "results" / "ledger.jsonl"), repo=worktree
    ) as there:
        run_until_refused(there, 3)
        spent_there = there.project_spent
    # The main checkout's own results/ledger.jsonl has none of it.
    here_ledger = Ledger(frozen_repo / "results" / "ledger.jsonl")
    with SpendGuard("main", max_usd=1, ledger=here_ledger, repo=frozen_repo) as here:
        assert here_ledger.entries() == []
        assert spent_there > 0
        assert here.project_spent == pytest.approx(spent_there)
        assert here.run_spent == 0


def test_spend_in_either_ledger_counts_once(frozen_repo: Path, tmp_path: Path) -> None:
    """A clone with committed spend, a run in its main checkout, then a run in a worktree that
    branched before that run was committed: neither ledger holds everything."""
    committed = entry("earlier", 40.0)
    main_ledger = Ledger(frozen_repo / "results" / "ledger.jsonl")
    main_ledger.append(committed)
    with SpendGuard("main", max_usd=1, ledger=main_ledger, repo=frozen_repo) as here:
        run_until_refused(here, 2)
        main_spend = here.run_spent
    worktree = tmp_path / "worktree"
    git(frozen_repo, "worktree", "add", "-q", str(worktree))
    worktree_ledger = Ledger(worktree / "results" / "ledger.jsonl")
    worktree_ledger.append(committed)  # its committed ledger, without the main checkout's run
    with SpendGuard("pilot", max_usd=1, ledger=worktree_ledger, repo=worktree) as there:
        assert there.project_spent == pytest.approx(40.0 + main_spend)


def test_a_failed_ledger_write_is_not_recorded_twice(
    frozen_repo: Path, ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    guard = SpendGuard("run", max_usd=1, ledger=ledger, repo=frozen_repo)

    def disk_full(entry: LedgerEntry) -> None:
        raise OSError("no space left on device")

    monkeypatch.setattr(ledger, "append", disk_full)
    with pytest.raises(OSError, match="no space"):
        run_until_refused(guard, 1)
    # The shared copy holds the real call once, and the call stays counted.
    assert [e.upper_bound for e in guard.shared_ledger.entries()] == [False]
    assert guard.run_spent == pytest.approx(cost_usd(HAIKU, CALL))


def test_a_committed_ledger_counts_even_with_no_shared_copy(
    frozen_repo: Path, ledger: Ledger
) -> None:
    """A fresh clone has no shared copy; the committed ledger still holds the spend."""
    ledger.append(entry("earlier", 40.0))
    with SpendGuard("next", max_usd=1, ledger=ledger, repo=frozen_repo) as guard:
        assert guard.project_spent == pytest.approx(40.0)


# The guarded model and provider.


ENGLISH = (
    "The user asked for the deploy script to stop retrying failed uploads, and the assistant "
    "agreed to move the retry count into the config file before the next release. "
)


def test_the_certain_prompt_bound_is_bytes_plus_overhead() -> None:
    assert prompt_tokens_upper_bound("abc", "é") == 3 + 2 + REQUEST_OVERHEAD_TOKENS


def test_the_close_prompt_bound_is_twice_the_cl100k_count_plus_overhead() -> None:
    text = ENGLISH * 10
    assert prompt_tokens_close_bound(text) == 2 * count_tokens(text) + REQUEST_OVERHEAD_TOKENS
    # English runs over four bytes per cl100k token, so the bound is well under the byte count.
    assert prompt_tokens_close_bound(text) - REQUEST_OVERHEAD_TOKENS < len(text.encode()) / 2
    # It allows more than the estimator assumes the model's tokenizer needs.
    assert Assumptions().tokenizer_ratio < cost.TOKENS_PER_CL100K_BOUND


def test_the_close_prompt_bound_never_exceeds_the_byte_count() -> None:
    # Each part is bounded on its own: "ab" is one cl100k token, "é" two bytes.
    assert prompt_tokens_close_bound("ab", "é") == 2 + 2 + REQUEST_OVERHEAD_TOKENS
    assert prompt_tokens_close_bound("") == REQUEST_OVERHEAD_TOKENS


def test_a_pilot_sized_compactor_prompt_stays_in_the_standard_tier() -> None:
    """A first-cycle compactor request is about 115 kB. Counted as bytes it priced in Haiku's long
    tier at $0.112, more than the whole 3-case memories run was estimated at."""
    prompt = ENGLISH * (115_000 // len(ENGLISH))
    assert prompt_tokens_upper_bound(prompt) > 100_000
    bound = prompt_tokens_close_bound(prompt)
    assert bound < 100_000
    assert worst_case_usd(HAIKU, prompt_tokens=bound, max_output_tokens=16_000) < 0.02


def test_guarded_model_records_each_reply(frozen_repo: Path, ledger: Ledger) -> None:
    usage = Usage(input=900, cache_write=0, cache_read=0, output=400)
    inner = FakeModel(
        [tool_call_reply("search", {"query": "owner"}, usage=usage), text_reply("A", usage=usage)],
        name=HAIKU,
    )
    guard = SpendGuard("run", max_usd=1, ledger=ledger, repo=frozen_repo)
    model = GuardedModel(inner, guard, max_output_tokens=16_000)

    first = model.complete("system", [{"role": "user", "content": "q"}], [], "high")
    # The second request carries SDK blocks from the first reply, as the reader loop sends them.
    model.complete(
        "system",
        [
            {"role": "user", "content": "q"},
            {"role": "assistant", "content": first.content},
            {
                "role": "user",
                "content": [{"type": "tool_result", "tool_use_id": "toolu_fake", "content": "x"}],
            },
        ],
        [],
        "high",
    )

    entries = ledger.entries()
    assert [(e.model, e.input_tokens, e.output_tokens) for e in entries] == [(HAIKU, 900, 400)] * 2
    assert guard.run_spent == pytest.approx(2 * cost_usd(HAIKU, usage))


def test_guarded_model_passes_tool_choice_and_output_schema_through(
    frozen_repo: Path, ledger: Ledger
) -> None:
    inner = FakeModel([text_reply("A")], name=HAIKU)
    guard = SpendGuard("run", max_usd=1, ledger=ledger, repo=frozen_repo)
    model = GuardedModel(inner, guard, max_output_tokens=16_000)
    schema = {"type": "object", "properties": {"Q1": {"type": "string"}}}
    model.complete(
        "system",
        [{"role": "user", "content": "q"}],
        [],
        "high",
        tool_choice={"type": "none"},
        output_schema=schema,
    )
    (request,) = inner.requests
    assert request.tool_choice == {"type": "none"}
    assert request.output_schema == schema
    assert len(ledger.entries()) == 1


def test_guarded_model_refuses_before_calling(frozen_repo: Path, ledger: Ledger) -> None:
    inner = FakeModel([text_reply("A")], name=HAIKU)
    guard = SpendGuard("run", max_usd=0.001, ledger=ledger, repo=frozen_repo)
    model = GuardedModel(inner, guard, max_output_tokens=16_000)
    with pytest.raises(SpendCapError):
        model.complete("system", [{"role": "user", "content": "q"}], [], "high")
    assert inner.requests == []
    assert ledger.entries() == []


class BlockingModel(FakeModel):
    """Holds each request until `release` is set, so calls overlap."""

    def __init__(self, replies: int) -> None:
        super().__init__([text_reply("A")] * replies, name=HAIKU)
        self.release = threading.Event()
        self.started = threading.Event()

    def complete(self, *args: Any, **kwargs: Any) -> Reply:
        self.started.set()
        assert self.release.wait(timeout=5)
        return super().complete(*args, **kwargs)


def test_guarded_model_waits_for_calls_in_flight(frozen_repo: Path, ledger: Ledger) -> None:
    inner = BlockingModel(2)
    messages: list[Any] = [{"role": "user", "content": "q"}]
    bound = prompt_tokens_upper_bound("system", json.dumps([messages, [], None, None]))
    worst = worst_case_usd(HAIKU, prompt_tokens=bound, max_output_tokens=1_000)
    guard = SpendGuard("run", max_usd=worst * 1.5, ledger=ledger, repo=frozen_repo)
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        # The second call found no room beside the first; let the first finish.
        waits.append(seconds)
        inner.release.set()
        time.sleep(0.01)

    model = GuardedModel(inner, guard, max_output_tokens=1_000, sleep=sleep)
    first = threading.Thread(target=model.complete, args=("system", messages, [], "high"))
    first.start()
    assert inner.started.wait(timeout=5)
    model.complete("system", messages, [], "high")
    first.join(timeout=5)

    assert waits
    assert len(ledger.entries()) == 2


def test_guarded_model_refuses_unpriced_models(frozen_repo: Path, ledger: Ledger) -> None:
    inner = FakeModel([text_reply("A")])  # named "fake", which has no prices
    guard = SpendGuard("run", max_usd=1, ledger=ledger, repo=frozen_repo)
    with pytest.raises(UnpricedModelError):
        GuardedModel(inner, guard, max_output_tokens=16_000).complete("s", [], [], "high")
    assert inner.requests == []


@dataclass
class CappedFakeModel(FakeModel):
    """A fake with a `max_tokens`, like `AnthropicModel`."""

    max_tokens: int = 16_000


def test_guarded_model_takes_the_inner_models_output_cap(frozen_repo: Path, ledger: Ledger) -> None:
    guard = SpendGuard("run", max_usd=1, ledger=ledger, repo=frozen_repo)
    inner = CappedFakeModel([text_reply("A")], name=HAIKU, max_tokens=8_000)
    assert GuardedModel(inner, guard).max_output_tokens == 8_000
    with pytest.raises(ValueError, match="differs"):
        GuardedModel(inner, guard, max_output_tokens=4_000)
    with pytest.raises(ValueError, match="pass max_output_tokens"):
        GuardedModel(FakeModel([], name=HAIKU), guard)


def status_error(status: int) -> anthropic.APIStatusError:
    request = httpx2.Request("POST", "https://api.invalid/v1/messages")
    response = httpx2.Response(status, request=request)
    error_class = {429: anthropic.RateLimitError, 504: anthropic.InternalServerError}.get(
        status, anthropic.InternalServerError
    )
    return error_class(f"status {status}", response=response, body=None)


class ScriptedErrorModel(FakeModel):
    """Raises the given errors in turn before replying."""

    def __init__(self, errors: list[BaseException]) -> None:
        super().__init__([text_reply("A")], name=HAIKU)
        self.errors = errors

    def complete(self, *args: Any, **kwargs: Any) -> Reply:
        if self.errors:
            raise self.errors.pop(0)
        return super().complete(*args, **kwargs)


def test_a_rejected_request_is_released_unrecorded(frozen_repo: Path, ledger: Ledger) -> None:
    guard = SpendGuard("run", max_usd=1, ledger=ledger, repo=frozen_repo)
    model = GuardedModel(
        ScriptedErrorModel([status_error(429), status_error(500)]), guard, max_output_tokens=1_000
    )
    for _ in range(2):
        with pytest.raises(anthropic.APIStatusError):
            model.complete("s", [{"role": "user", "content": "q"}], [], "high")
    assert ledger.entries() == []
    assert guard.run_spent == 0


def test_a_gateway_timeout_counts_its_worst_case(frozen_repo: Path, ledger: Ledger) -> None:
    guard = SpendGuard("run", max_usd=1, ledger=ledger, repo=frozen_repo)
    model = GuardedModel(ScriptedErrorModel([status_error(504)]), guard, max_output_tokens=1_000)
    with pytest.raises(anthropic.APIStatusError):
        model.complete("s", [{"role": "user", "content": "q"}], [], "high")
    assert [e.upper_bound for e in ledger.entries()] == [True]


def compactor_request(prompt: str = "Summarise the conversation.") -> CompletionRequest:
    return CompletionRequest(model=HAIKU, prompt=prompt, system="You compact.", max_tokens=16_000)


def test_guarded_provider_records_each_compactor_call(frozen_repo: Path, ledger: Ledger) -> None:
    inner = MockProvider(default="- a fact")
    guard = SpendGuard("memories", max_usd=1, ledger=ledger, repo=frozen_repo)
    provider = GuardedProvider(inner, guard)

    response = asyncio.run(provider.complete(compactor_request("x" * 4_000)))

    assert response.text == "- a fact"
    (recorded,) = ledger.entries()
    assert (recorded.run_id, recorded.model) == ("memories", HAIKU)
    assert (recorded.input_tokens, recorded.output_tokens) == (1_000, 2)


class CachingProvider(Provider):
    """Reports usage the way CompactBench's Anthropic provider does."""

    key = "caching"

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        raw = {"cache_creation_input_tokens": 2_000, "cache_read_input_tokens": 30_000}
        return CompletionResponse(
            "ok", prompt_tokens=500, completion_tokens=900, model=HAIKU, raw=raw
        )


def test_guarded_provider_prices_cache_counts(frozen_repo: Path, ledger: Ledger) -> None:
    guard = SpendGuard("memories", max_usd=1, ledger=ledger, repo=frozen_repo)
    asyncio.run(GuardedProvider(CachingProvider(), guard).complete(compactor_request()))
    (recorded,) = ledger.entries()
    usage = Tokens(input=500, cache_write=2_000, cache_read=30_000, output=900)
    assert recorded.usd == pytest.approx(cost_usd(HAIKU, usage))
    assert (recorded.cache_write_tokens, recorded.cache_read_tokens) == (2_000, 30_000)


class RefusingProvider(Provider):
    """Raises after the request ran, as CompactBench's providers do on a refusal."""

    key = "refusing"

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        raise ProviderResponseError("declined")


def test_guarded_provider_counts_a_failed_call_at_its_worst(
    frozen_repo: Path, ledger: Ledger
) -> None:
    guard = SpendGuard("memories", max_usd=1, ledger=ledger, repo=frozen_repo)
    with pytest.raises(ProviderResponseError):
        asyncio.run(GuardedProvider(RefusingProvider(), guard).complete(compactor_request()))
    (failed,) = ledger.entries()
    assert failed.upper_bound
    assert failed.usd > 16_000 * 0.50 / 1e6


def test_guarded_provider_refuses_before_calling(frozen_repo: Path, ledger: Ledger) -> None:
    inner = MockProvider(default="- a fact")
    guard = SpendGuard("memories", max_usd=0.001, ledger=ledger, repo=frozen_repo)
    with pytest.raises(SpendCapError):
        asyncio.run(GuardedProvider(inner, guard).complete(compactor_request()))
    assert inner.calls == []


class SlowProvider(Provider):
    """Answers after yielding to the event loop, so calls overlap; reports fixed usage."""

    key = "slow"

    def __init__(self) -> None:
        self.calls = 0

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        self.calls += 1
        for _ in range(3):
            await asyncio.sleep(0)
        return CompletionResponse("ok", prompt_tokens=8_000, completion_tokens=1_500, model=HAIKU)


def test_guarded_provider_finishes_a_concurrent_run_capped_at_one_and_a_half_times_its_cost(
    frozen_repo: Path, ledger: Ledger
) -> None:
    """Three cases of five compactor calls each, run side by side under a cap of 1.5 times what
    they cost. Each call's worst case (its 16,000-token output allowance) is several times its
    real cost, so not every call fits beside the others; those wait instead of stopping the run."""
    per_call = cost_usd(HAIKU, Tokens(input=8_000, output=1_500))
    guard = SpendGuard("memories", max_usd=15 * per_call * 1.5, ledger=ledger, repo=frozen_repo)
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        await asyncio.sleep(0)

    provider = GuardedProvider(SlowProvider(), guard, sleep=sleep)

    async def case() -> None:
        for _ in range(5):
            await provider.complete(compactor_request(ENGLISH * 200))

    async def run() -> None:
        await asyncio.gather(case(), case(), case())

    asyncio.run(run())
    assert len(ledger.entries()) == 15
    assert waits
    assert guard.run_spent == pytest.approx(15 * per_call)


def test_a_call_waiting_for_room_does_not_start_once_the_guard_stops(
    frozen_repo: Path, ledger: Ledger
) -> None:
    request = compactor_request()
    parts = (request.system or "", request.prompt)
    worst = worst_case_usd(
        HAIKU, prompt_tokens=prompt_tokens_close_bound(*parts), max_output_tokens=16_000
    )
    guard = SpendGuard("memories", max_usd=worst * 1.5, ledger=ledger, repo=frozen_repo)
    inner = SlowProvider()
    provider = GuardedProvider(inner, guard)

    async def stop_while_waiting(seconds: float) -> None:
        guard.stop("the other case failed")

    waiting = GuardedProvider(inner, guard, sleep=stop_while_waiting)

    async def run() -> None:
        first = asyncio.create_task(provider.complete(request))
        await asyncio.sleep(0)  # the first call is in flight
        with pytest.raises(RunStoppedError):
            await waiting.complete(request)
        await first

    asyncio.run(run())
    # The call in flight landed; the waiting one never reached the model.
    assert inner.calls == 1
    assert len(ledger.entries()) == 1


class TimingOutProvider(Provider):
    """Answers after yielding to the event loop, so calls overlap, but times out on a prompt of
    "time out". Counts the calls it answers."""

    key = "timing-out"

    def __init__(self) -> None:
        self.answered = 0

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        for _ in range(3):
            await asyncio.sleep(0)
        if request.prompt == "time out":
            raise anthropic.APITimeoutError(
                httpx2.Request("POST", "https://api.invalid/v1/messages")
            )
        self.answered += 1
        return CompletionResponse("ok", prompt_tokens=10, completion_tokens=10, model=HAIKU)


def test_no_call_starts_after_a_billed_failure_in_a_concurrent_run(
    frozen_repo: Path, ledger: Ledger
) -> None:
    """Nothing calls `stop`: the failed call stops the guard itself, so the other case's call in
    flight lands and its next call is refused."""
    guard = SpendGuard("memories", max_usd=1, ledger=ledger, repo=frozen_repo)
    inner = TimingOutProvider()
    provider = GuardedProvider(inner, guard)

    async def failing_case() -> None:
        await provider.complete(compactor_request("time out"))

    async def other_case() -> None:
        await provider.complete(compactor_request())
        await provider.complete(compactor_request())

    async def run() -> tuple[BaseException | None, BaseException | None]:
        return await asyncio.gather(failing_case(), other_case(), return_exceptions=True)

    failed, other = asyncio.run(run())
    assert isinstance(failed, anthropic.APITimeoutError)
    assert isinstance(other, RunStoppedError)
    assert inner.answered == 1
    assert [e.upper_bound for e in ledger.entries()] == [True, False]


class FlakyProvider(Provider):
    """Fails with the given errors in turn, then answers like CompactBench's Anthropic provider."""

    key = "flaky"

    def __init__(self, errors: list[BaseException]) -> None:
        self.errors = errors
        self.calls = 0

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return CompletionResponse("ok", prompt_tokens=500, completion_tokens=900, model=HAIKU)


async def no_sleep(seconds: float) -> None:
    pass


def test_guarded_provider_retries_server_errors_one_paid_call_each(
    frozen_repo: Path, ledger: Ledger
) -> None:
    inner = FlakyProvider([status_error(529), status_error(500)])
    guard = SpendGuard("memories", max_usd=1, ledger=ledger, repo=frozen_repo)
    provider = GuardedProvider(inner, guard, sleep=no_sleep)
    assert asyncio.run(provider.complete(compactor_request())).text == "ok"
    assert inner.calls == 3
    # The rejected attempts weren't billed; only the answer is recorded.
    assert [e.upper_bound for e in ledger.entries()] == [False]


def test_guarded_provider_leaves_rate_limits_to_the_inner_provider(
    frozen_repo: Path, ledger: Ledger
) -> None:
    inner = FlakyProvider([status_error(429)])
    guard = SpendGuard("memories", max_usd=1, ledger=ledger, repo=frozen_repo)
    with pytest.raises(anthropic.RateLimitError):
        asyncio.run(GuardedProvider(inner, guard, sleep=no_sleep).complete(compactor_request()))
    assert inner.calls == 1
    assert ledger.entries() == []


def test_guarded_provider_does_not_retry_gateway_timeouts(
    frozen_repo: Path, ledger: Ledger
) -> None:
    inner = FlakyProvider([status_error(504)])
    guard = SpendGuard("memories", max_usd=1, ledger=ledger, repo=frozen_repo)
    with pytest.raises(anthropic.InternalServerError):
        asyncio.run(GuardedProvider(inner, guard, sleep=no_sleep).complete(compactor_request()))
    assert inner.calls == 1
    assert [e.upper_bound for e in ledger.entries()] == [True]


def test_guarded_provider_does_not_retry_timeouts(frozen_repo: Path, ledger: Ledger) -> None:
    request = httpx2.Request("POST", "https://api.invalid/v1/messages")
    inner = FlakyProvider([anthropic.APITimeoutError(request)])
    guard = SpendGuard("memories", max_usd=1, ledger=ledger, repo=frozen_repo)
    with pytest.raises(anthropic.APITimeoutError):
        asyncio.run(GuardedProvider(inner, guard, sleep=no_sleep).complete(compactor_request()))
    assert inner.calls == 1
    assert [e.upper_bound for e in ledger.entries()] == [True]


def anthropic_provider(provider_retries: int, client_retries: int) -> AnthropicProvider:
    """An `AnthropicProvider` with the given retry settings, built without credentials."""
    provider = AnthropicProvider.__new__(AnthropicProvider)
    provider._max_retries = provider_retries  # pyright: ignore[reportPrivateUsage]
    provider._client = SimpleNamespace(max_retries=client_retries)  # pyright: ignore[reportPrivateUsage]
    return provider


def test_anthropic_provider_still_keeps_its_retry_settings_where_the_check_reads_them() -> None:
    """The check reads two private attributes. A CompactBench upgrade renaming them fails here."""
    source = inspect.getsource(AnthropicProvider.__init__)
    assert "self._max_retries = max_retries" in source
    assert "self._client" in source


@pytest.mark.parametrize(("provider_retries", "client_retries"), [(3, 2), (1, 2), (3, 0)])
def test_guarded_provider_refuses_an_anthropic_provider_that_retries(
    frozen_repo: Path, ledger: Ledger, provider_retries: int, client_retries: int
) -> None:
    guard = SpendGuard("memories", max_usd=1, ledger=ledger, repo=frozen_repo)
    with pytest.raises(ValueError, match="may have been billed"):
        GuardedProvider(anthropic_provider(provider_retries, client_retries), guard)
    GuardedProvider(anthropic_provider(1, 0), guard)


@pytest.mark.integration
def test_memory_production_goes_through_the_guard(frozen_repo: Path, ledger: Ledger) -> None:
    from backread_exp.compact import produce_memories
    from backread_exp.dataset import load_practice

    case = load_practice()[0]
    guard = SpendGuard("memories", max_usd=5, ledger=ledger, repo=frozen_repo)
    provider = GuardedProvider(MockProvider(default="- a fact"), guard)

    async def every_memory() -> None:
        async for _ in produce_memories(case, budget=1024, provider=provider):
            pass

    asyncio.run(every_memory())

    assert len(ledger.entries()) == len(case.cycles)
    assert guard.run_spent > 0


# The estimator.


def test_every_arm_has_assumptions() -> None:
    for arm in ARMS:
        requests = assumed_question(arm, conversation_tokens=40_000)
        assert requests
        assert all(r.output > 0 for r in requests)
    with pytest.raises(ValueError, match="unknown arm"):
        assumed_question("bigger", conversation_tokens=40_000)


def test_arms_cost_in_the_expected_order() -> None:
    def per_question(arm: str) -> float:
        return estimate(HAIKU, assumed_question(arm, conversation_tokens=40_000)).usd

    assert (
        per_question("floor")
        < per_question("summary")
        < per_question("summary-big")
        < per_question("ceiling")
    )
    assert per_question("summary") < per_question("search") < per_question("search-nudged")


def test_search_requests_grow_with_each_search() -> None:
    requests = assumed_question("search-nudged", conversation_tokens=40_000)
    assert len(requests) == 3
    assert requests[0].input < requests[1].input < requests[2].input
    assert len(assumed_question("search", conversation_tokens=40_000)) == 2


def test_ceiling_reads_its_conversation_from_the_cache() -> None:
    (request,) = assumed_question(
        "ceiling", conversation_tokens=50_000, assumptions=Assumptions(tokenizer_ratio=1.0)
    )
    assert request.cache_write + request.cache_read == pytest.approx(50_000)
    assert request.cache_read > 5 * request.cache_write


def test_estimate_multiplies_tokens_by_calls() -> None:
    requests = [Tokens(input=1_000, output=100), Tokens(input=2_000, cache_read=500, output=200)]
    once = estimate(HAIKU, requests)
    many = estimate(HAIKU, requests, times=38 * 48)
    assert many.requests == 2 * 38 * 48
    assert many.input == 3_000 * 38 * 48
    assert many.cache_read == 500 * 38 * 48
    assert many.usd == pytest.approx(once.usd * 38 * 48)
    assert once.usd == pytest.approx(sum(cost_usd(HAIKU, r) for r in requests))


def test_measured_requests_replace_the_assumptions() -> None:
    """After the pilot, its real usages are priced one by one and scaled up to the run."""
    pilot = [Tokens(input=150_000, output=100), Tokens(input=10_000, output=100)]
    scaled = estimate(HAIKU, pilot, times=16)
    # The long request pays its higher tier; averaging first would have hidden it.
    assert scaled.usd == pytest.approx(16 * (cost_usd(HAIKU, pilot[0]) + cost_usd(HAIKU, pilot[1])))
    averaged = Tokens(input=80_000, output=100)
    assert scaled.usd > 16 * 2 * cost_usd(HAIKU, averaged)


def test_the_compactors_anthropic_provider_passes_the_retry_check(
    frozen_repo: Path, ledger: Ledger
) -> None:
    """It builds without CompactBench's key variable (the SDK resolves credentials when a request
    is made) and retries only what `GuardedProvider` allows."""
    from backread_exp.compact import CompactorAnthropicProvider

    guard = SpendGuard("memories", max_usd=1, ledger=ledger, repo=frozen_repo)

    GuardedProvider(CompactorAnthropicProvider(), guard)
