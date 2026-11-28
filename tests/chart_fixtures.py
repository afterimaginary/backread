"""A synthetic but plausible `summary.json` for the chart tests, built by the real `summarize`.

Outcomes are drawn from a seeded generator so every chart has something to show: the `summary`
arm's answer decides each question's summary state, and the search arms recover *missing*
questions more often than *misled* ones. None of these numbers is a result.
"""

import random
from dataclasses import replace
from typing import Any

from analysis_fixtures import trace

from backread_exp.analyze import FAMILIES, make_run, summarize
from backread_exp.model import Usage
from backread_exp.trace import Trace

CASES = [f"case-{i}" for i in range(6)]
CYCLES = (0, 4)
QUESTIONS_PER_FAMILY = 2

TOKENS = {
    "floor": 350,
    "summary": 1_500,
    "summary-big": 4_800,
    "search": 2_600,
    "search-nudged": 4_100,
    "ceiling": 26_000,
}

# P(correct) by the summary arm's outcome: held, missing (abstained), misled (wrong).
RECOVERY = {
    "summary-big": (0.95, 0.45, 0.35),
    "search": (0.95, 0.6, 0.2),
    "search-nudged": (0.95, 0.75, 0.4),
}
SEARCH_RATE = {"search": (0.1, 0.7, 0.25), "search-nudged": (0.5, 0.9, 0.7)}


def _traces(seed: int, model: str = "fake", arms: tuple[str, ...] = tuple(TOKENS)) -> list[Trace]:
    rng = random.Random(seed)
    out: list[Trace] = []
    for case in CASES:
        for cycle in CYCLES:
            for f, family in enumerate(FAMILIES):
                for q in range(QUESTIONS_PER_FAMILY):
                    key = f"{family}-{q}"
                    hard = 0.08 * f + (0.12 if cycle else 0.0)
                    summary_outcome = rng.choices(
                        ("held", "missing", "misled"), (0.6 - hard, 0.2 + hard / 2, 0.2 + hard / 2)
                    )[0]
                    shared: dict[str, Any] = {
                        "stale_possible": q == 0,
                        "trap_possible": q == 1,
                        "model": model,
                    }
                    for arm in arms:
                        out.append(
                            _trace(
                                rng, arm, case, cycle, key, family, summary_outcome, hard, shared
                            )
                        )
    return out


def _trace(
    rng: random.Random,
    arm: str,
    case: str,
    cycle: int,
    key: str,
    family: str,
    summary_outcome: str,
    hard: float,
    shared: dict[str, Any],
) -> Trace:
    state = ("held", "missing", "misled").index(summary_outcome)
    searches = 0
    if arm == "floor":
        right = rng.random() < 0.04
    elif arm == "ceiling":
        right = rng.random() < 0.95 - hard / 3
    elif arm == "summary":
        right = summary_outcome == "held"
    else:
        right = rng.random() < RECOVERY[arm][state]
        if arm in SEARCH_RATE and rng.random() < SEARCH_RATE[arm][state]:
            searches = rng.randint(1, 3)
    tokens = int(TOKENS[arm] * rng.uniform(0.8, 1.2))
    wrong: dict[str, Any] = {}
    if not right:
        if arm == "floor" or (arm == "summary" and summary_outcome == "missing"):
            wrong = {"answer": "NOT_STATED", "abstained": True}
        elif shared["stale_possible"] and rng.random() < 0.5:
            wrong = {"stale": True}
        elif shared["trap_possible"] and rng.random() < 0.4:
            wrong = {"trapped": True}
    return trace(
        arm,
        case,
        cycle,
        key,
        family,
        1.0 if right else 0.0,
        searches=searches,
        usage=Usage(tokens - 200, 0, 0, 200),
        usd=tokens * 1e-6,
        **shared,
        **wrong,
    )


def _flip(t: Trace) -> Trace:
    """The same question answered the other way: right becomes wrong, anything else right."""
    score = 0.0 if t.result.score == 1 else 1.0
    return replace(
        t, result=t.result.model_copy(update={"score": score, "abstained": False, "stale": False})
    )


def chart_summary(*, third: bool = False) -> dict[str, Any]:
    """Every section filled: main run, a second `summary` run and a second-model run, and with
    `third` a third-model run too."""
    main = make_run(_traces(1), CASES)
    rng = random.Random(2)
    rerun = make_run([_flip(t) if rng.random() < 0.1 else t for t in main.arms["summary"]], CASES)
    sonnet = make_run(
        [
            t
            for t in _traces(
                3,
                model="claude-sonnet-5-5",
                arms=("summary", "summary-big", "search", "search-nudged"),
            )
            if t.cycle == 4 and t.question_key.endswith("-0")
        ],
        CASES,
    )
    opus = None
    if third:
        opus = make_run(
            [
                t
                for t in _traces(
                    4,
                    model="claude-opus-5-5",
                    arms=("summary", "summary-big", "search", "search-nudged"),
                )
                if t.cycle == 4 and t.question_key.endswith("-0")
            ],
            CASES,
        )
    out = summarize(main, rerun, sonnet, opus)
    out["main"]["model"] = "claude-haiku-5-5"
    return out
