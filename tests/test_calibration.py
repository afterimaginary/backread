"""The estimator's measured assumptions match the saved traces they were measured from, and
the estimator reproduces what those runs cost. Only the first `PILOT_CASES` cases count: the
main run resumed the pilot's directory, and the assumptions come from the pilot alone."""

from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from statistics import mean
from typing import Any, cast

import pytest

from backread_exp.analyze import manifest_case_order
from backread_exp.arms import Arm
from backread_exp.cost import (
    OPUS_HIGH,
    PILOT,
    REPO_ROOT,
    SONNET_HIGH,
    SONNET_MEDIUM,
    Assumptions,
    estimate,
)
from backread_exp.estimate import _question_requests  # pyright: ignore[reportPrivateUsage]
from backread_exp.gates import PILOT_CASES
from backread_exp.trace import Trace, read_traces

RESULTS = REPO_ROOT / "results"
MEASURED: list[tuple[Assumptions, str, Path]] = [
    (PILOT, "claude-haiku-5-5", RESULTS / "runs" / "main-claude-haiku-5-5"),
    (SONNET_HIGH, "claude-sonnet-5-5", RESULTS / "calibration" / "reader-sonnet-high"),
    (SONNET_MEDIUM, "claude-sonnet-5-5", RESULTS / "calibration" / "reader-sonnet-medium"),
    (OPUS_HIGH, "claude-opus-5-5", RESULTS / "calibration" / "reader-opus-high"),
]
SEARCH_ARMS = ("search", "search-nudged")
CASES = frozenset(manifest_case_order()[:PILOT_CASES])


def measured(run_dir: Path) -> list[Trace]:
    """The traces the assumptions were measured from: the first `PILOT_CASES` cases'."""
    return [t for t in read_traces(run_dir) if t.case_id in CASES]


def traces(run_dir: Path, arm: str) -> list[Trace]:
    found = [t for t in measured(run_dir) if t.arm == arm]
    assert found, f"no {arm} traces in {run_dir}"
    return found


def usage(reply: dict[str, Any]) -> dict[str, int]:
    return reply["usage"]


def prompt(reply: dict[str, Any]) -> int:
    u = usage(reply)
    return (
        u["input_tokens"]
        + (u.get("cache_creation_input_tokens") or 0)
        + (u.get("cache_read_input_tokens") or 0)
    )


def measured_arms(run_dir: Path) -> list[str]:
    return sorted({t.arm for t in measured(run_dir)})


@pytest.mark.parametrize(("assumptions", "model", "run_dir"), MEASURED)
def test_output_per_request_is_the_measured_mean(
    assumptions: Assumptions, model: str, run_dir: Path
) -> None:
    for arm in measured_arms(run_dir):
        outputs = [usage(r)["output_tokens"] for t in traces(run_dir, arm) for r in t.replies]
        assert assumptions.output_per_request[arm] == round(mean(outputs)), arm


@pytest.mark.parametrize(("assumptions", "model", "run_dir"), MEASURED)
def test_tool_rounds_are_the_measured_counts(
    assumptions: Assumptions, model: str, run_dir: Path
) -> None:
    for arm in SEARCH_ARMS:
        rounds = Counter(len(t.replies) - 1 for t in traces(run_dir, arm))
        assert dict(assumptions.tool_rounds[arm]) == dict(rounds), arm


@pytest.mark.parametrize(("assumptions", "model", "run_dir"), MEASURED)
def test_search_result_is_the_measured_growth_per_round(
    assumptions: Assumptions, model: str, run_dir: Path
) -> None:
    growth = [
        prompt(after) - prompt(before) - usage(before)["output_tokens"]
        for arm in SEARCH_ARMS
        for t in traces(run_dir, arm)
        for before, after in zip(t.replies, t.replies[1:], strict=False)
    ]
    assert assumptions.search_result == round(mean(growth))


def projected_usd(group: Sequence[Trace], model: str, a: Assumptions) -> float:
    """What the estimator projects for one case and cycle's questions, from their real prompt."""
    whole = round(mean(prompt(t.replies[0]) for t in group))
    arm = cast(Arm, group[0].arm)
    requests = _question_requests(arm, whole, 0, len(group), 1, a)
    return sum(estimate(model, [r], times=n).usd for r, n in requests)


@pytest.mark.parametrize(("assumptions", "model", "run_dir"), MEASURED)
def test_the_estimate_reproduces_what_each_arm_cost(
    assumptions: Assumptions, model: str, run_dir: Path
) -> None:
    """Every arm but `ceiling`, whose pilot started with a warm cache (docs/pilot.md), comes
    within 2.5% of the traces' dollars when the estimator is given the real prompts."""
    for arm in measured_arms(run_dir):
        if arm == "ceiling":
            continue
        groups: dict[tuple[str, int], list[Trace]] = {}
        for t in traces(run_dir, arm):
            groups.setdefault((t.case_id, t.cycle), []).append(t)
        projected = sum(projected_usd(g, model, assumptions) for g in groups.values())
        actual = sum(t.usd for t in traces(run_dir, arm))
        assert projected == pytest.approx(actual, rel=0.025), arm
