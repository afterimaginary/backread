"""Metrics, hypothesis verdicts and Markdown tables, computed from saved traces alone.

Every definition here is PLAN.md's: score, usable answer, stale-answer and trap rates, tokens
and dollars, summary state, search behaviour, flip rate, intervals and verdict rules. `summarize`
turns the traces of the main run (and optionally the second `summary` run and the second-model
run) into one JSON-ready dict, `tables` renders it as Markdown, and `main` writes both:

    uv run python -m backread_exp.analyze --main RUN_DIR [--summary-rerun RUN_DIR]
        [--second-model RUN_DIR] [--out results]

Nothing here touches the network or a model. Traces are sorted by case order, cycle and question
key before anything is summed, so the output depends only on which traces exist, not on the
order they were written in. Rates that decide a verdict are compared as exact fractions; floats
are only for display and for the bootstrap. The output format is in docs/metrics.md.
"""

import argparse
import json
import random
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from statistics import fmean
from typing import Any, Literal

from compactbench.scenarios import PUBLIC_FAMILIES

from backread_exp.reader import SEARCH_LIMIT
from backread_exp.sample import read_manifest
from backread_exp.scoring import ProbeResult, counted
from backread_exp.trace import Trace, read_traces

ARMS = ("floor", "summary", "summary-big", "search", "search-nudged", "ceiling")
"""Every arm, in the order tables list them. A paired difference is a later arm minus an earlier."""

SEARCH_ARMS = ("search", "search-nudged")

FAMILIES: tuple[str, ...] = PUBLIC_FAMILIES
"""The eight families a score is balanced over."""

BOOTSTRAP_SEED = 20261128
BOOTSTRAP_RESAMPLES = 1000

type State = Literal["held", "missing", "misled"]
STATES: tuple[State, ...] = ("held", "missing", "misled")

type QuestionKey = tuple[str, int, str]
"""(case id, cycle, question key): one question. Arms and runs join on it."""

type Estimate = dict[str, float | None]
"""{"point", "low", "high"}: a statistic and its 95% interval. None where undefined."""


# --- Runs -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Run:
    """The traces of one run, by arm, sorted so every sum is taken in the same order."""

    model: str
    effort: str
    run_ids: tuple[str, ...]
    cases: tuple[str, ...]
    """Every case with a trace, in case order. The bootstrap resamples these."""
    arms: dict[str, tuple[Trace, ...]]
    """By arm in `ARMS` order; each arm's traces in case order, then cycle, then question key."""


def make_run(traces: Iterable[Trace], case_order: Sequence[str]) -> Run:
    """Group traces into a run. They must share one model and effort, with no question twice."""
    traces = list(traces)
    if not traces:
        raise ValueError("a run needs at least one trace")
    readers = {(trace.model, trace.effort) for trace in traces}
    if len(readers) != 1:
        raise ValueError(f"a run has one reader model and effort, not {sorted(readers)}")
    position = {case_id: index for index, case_id in enumerate(case_order)}
    seen: set[tuple[str, str, int, str]] = set()
    for trace in traces:
        if trace.arm not in ARMS:
            raise ValueError(f"unknown arm {trace.arm!r}")
        if trace.family not in FAMILIES:
            raise ValueError(f"unknown family {trace.family!r}")
        if trace.case_id not in position:
            raise ValueError(f"case {trace.case_id} is not in the case order")
        if trace.question_id in seen:
            raise ValueError(f"two traces for {trace.question_id}")
        seen.add(trace.question_id)
    traces.sort(key=lambda t: (position[t.case_id], t.cycle, t.question_key))
    model, effort = readers.pop()
    return Run(
        model=model,
        effort=effort,
        run_ids=tuple(sorted({trace.run_id for trace in traces})),
        cases=tuple(sorted({t.case_id for t in traces}, key=position.__getitem__)),
        arms={arm: group for arm in ARMS if (group := tuple(t for t in traces if t.arm == arm))},
    )


def load_run(run_dirs: Sequence[Path], case_order: Sequence[str]) -> Run:
    """One run from one or more run directories, for example a reused pilot plus the rest."""
    return make_run((trace for run_dir in run_dirs for trace in read_traces(run_dir)), case_order)


def question_key(trace: Trace) -> QuestionKey:
    return (trace.case_id, trace.cycle, trace.question_key)


# --- Per-question facts ----------------------------------------------------------------------


def is_usable(trace: Trace) -> bool:
    """The final reply ended normally and the scorer read an answer from it.

    A refusal, a `max_tokens` stop, or a reply with no parsable `Q1` (the reader then passes no
    answer, which the scorer marks unanswered) is unusable.
    """
    return (
        bool(trace.replies)
        and trace.replies[-1].get("stop_reason") == "end_turn"
        and (trace.result.answered)
    )


def scored(trace: Trace) -> ProbeResult:
    """The scorer's result as it counts: an unusable answer scores 0, and is still counted."""
    if is_usable(trace) or trace.result.score == 0.0:
        return trace.result
    return trace.result.model_copy(update={"score": 0.0})


def is_correct(trace: Trace) -> bool:
    """Answered correctly: a usable answer scoring exactly 1. Partial credit doesn't count."""
    return scored(trace).score == 1.0


def searches(trace: Trace) -> int:
    """Searches run. Calls past the limit get the limit message instead, and are not searches."""
    return sum(call.result != SEARCH_LIMIT for call in trace.tool_calls)


def tokens(trace: Trace) -> int:
    """Every token billed for the question: uncached, cache write, cache read and output."""
    usage = trace.usage
    return usage.input + usage.cache_write + usage.cache_read + usage.output


def abstained(trace: Trace) -> bool:
    """The answer was "not stated", or an empty selection on a multi or list question."""
    result = trace.result
    return result.abstained or (result.format in ("multi", "list") and trace.answer == [])


def answered(trace: Trace) -> bool:
    """A usable answer that commits to a value: not an abstention. Only these can be stale."""
    return is_usable(trace) and not abstained(trace)


def summary_state(trace: Trace) -> State | None:
    """A `summary` reader's answer as a summary state, or None for a question that gets none.

    Abstention questions (no stated answer) and unusable answers get no state.
    """
    result = trace.result
    if result.expects_abstention or not is_usable(trace):
        return None
    if is_correct(trace):
        return "held"
    if abstained(trace):
        return "missing"
    return "misled"


@dataclass(frozen=True)
class SummaryStates:
    """Summary state per question, from one run of the `summary` arm."""

    states: dict[QuestionKey, State]
    abstention: int
    """Abstention questions, which get no state."""
    unusable: int
    """Other questions whose `summary` answer was unusable, which get no state either."""

    def counts(self) -> dict[str, int]:
        held_missing_misled = {state: 0 for state in STATES}
        for state in self.states.values():
            held_missing_misled[state] += 1
        return {**held_missing_misled, "abstention": self.abstention, "unusable": self.unusable}


def summary_states(run: Run) -> SummaryStates:
    """Summary states from a run's `summary` arm."""
    states: dict[QuestionKey, State] = {}
    abstention = unusable = 0
    for trace in run.arms.get("summary", ()):
        state = summary_state(trace)
        if state is not None:
            states[question_key(trace)] = state
        elif trace.result.expects_abstention:
            abstention += 1
        else:
            unusable += 1
    return SummaryStates(states, abstention, unusable)


# --- Aggregates ------------------------------------------------------------------------------


def _ratio(part: int, whole: int) -> Fraction | None:
    return Fraction(part, whole) if whole else None


def _float(value: Fraction | None) -> float | None:
    return None if value is None else float(value)


@dataclass(frozen=True)
class _Tally:
    """The sums a score and the two rates are built from, over some traces."""

    family_sum: tuple[float, ...]
    family_counted: tuple[int, ...]
    stale: int
    stale_pool: int
    trapped: int
    trap_pool: int
    answered: int = 0
    answered_wrong: int = 0
    stale_answered: int = 0
    """Questions in the stale-answer pool that got an answer (`answered`)."""


def _tally(traces: Iterable[Trace]) -> _Tally:
    family_sum = [0.0] * len(FAMILIES)
    family_counted = [0] * len(FAMILIES)
    stale = stale_pool = trapped = trap_pool = 0
    gave = wrong = stale_gave = 0
    for trace in traces:
        result = scored(trace)
        if answered(trace):
            gave += 1
            wrong += not is_correct(trace)
            stale_gave += result.stale_possible
        index = FAMILIES.index(trace.family)
        for value in counted([result]):
            family_sum[index] += value
            family_counted[index] += 1
        stale_pool += result.stale_possible
        stale += result.stale_possible and result.stale
        trap_pool += result.trap_possible
        trapped += result.trap_possible and result.trapped
    return _Tally(
        family_sum=tuple(family_sum),
        family_counted=tuple(family_counted),
        stale=stale,
        stale_pool=stale_pool,
        trapped=trapped,
        trap_pool=trap_pool,
        answered=gave,
        answered_wrong=wrong,
        stale_answered=stale_gave,
    )


def _family_means(tally: _Tally) -> list[float]:
    """Each family's counted mean; a family with no counted results scores 0."""
    return [
        total / n if n else 0.0
        for total, n in zip(tally.family_sum, tally.family_counted, strict=True)
    ]


def _merge(tallies: Iterable[_Tally]) -> _Tally:
    family_sum = [0.0] * len(FAMILIES)
    family_counted = [0] * len(FAMILIES)
    stale = stale_pool = trapped = trap_pool = 0
    gave = wrong = stale_gave = 0
    for tally in tallies:
        for index in range(len(FAMILIES)):
            family_sum[index] += tally.family_sum[index]
            family_counted[index] += tally.family_counted[index]
        stale += tally.stale
        stale_pool += tally.stale_pool
        trapped += tally.trapped
        trap_pool += tally.trap_pool
        gave += tally.answered
        wrong += tally.answered_wrong
        stale_gave += tally.stale_answered
    return _Tally(
        family_sum=tuple(family_sum),
        family_counted=tuple(family_counted),
        stale=stale,
        stale_pool=stale_pool,
        trapped=trapped,
        trap_pool=trap_pool,
        answered=gave,
        answered_wrong=wrong,
        stale_answered=stale_gave,
    )


STATISTICS = ("score", "stale_rate", "trap_rate", "wrong_among_answered", "stale_among_answered")
"""What gets an interval, per arm and as a paired difference. The last two are analyses added
after the plan (PLAN.md, Deviations): an abstention can never be stale or wrong in the same way
as a committed answer, so they count only answers that commit to a value."""


def _statistics(tally: _Tally) -> dict[str, float | None]:
    return {
        "score": fmean(_family_means(tally)),
        "stale_rate": _float(_ratio(tally.stale, tally.stale_pool)),
        "trap_rate": _float(_ratio(tally.trapped, tally.trap_pool)),
        "wrong_among_answered": _float(_ratio(tally.answered_wrong, tally.answered)),
        "stale_among_answered": _float(_ratio(tally.stale, tally.stale_answered)),
    }


def family_scores(traces: Iterable[Trace]) -> dict[str, Fraction]:
    """Each family's mean counted score, summed exactly; 0 for a family with none counted.

    Exact, so a family with 7 of 10 right is 0.7 when compared to a threshold, not a float a
    hair below it. The only rounding left is in the scorer's own partial-credit floats.
    """
    values: dict[str, list[Fraction]] = {family: [] for family in FAMILIES}
    for trace in traces:
        values[trace.family] += (Fraction(value) for value in counted([scored(trace)]))
    return {
        family: sum(v, Fraction(0)) / len(v) if v else Fraction(0) for family, v in values.items()
    }


def exact_score(traces: Iterable[Trace]) -> Fraction:
    """PLAN.md's score: the plain mean over the eight families of each one's counted mean."""
    return sum(family_scores(traces).values(), Fraction(0)) / len(FAMILIES)


def score(traces: Iterable[Trace]) -> float:
    """`exact_score` as a float."""
    return float(exact_score(traces))


def _point(traces: Sequence[Trace]) -> dict[str, Fraction | None]:
    """The statistics on the run itself, computed exactly."""
    tally = _tally(traces)
    return {
        "score": exact_score(traces),
        "stale_rate": _ratio(tally.stale, tally.stale_pool),
        "trap_rate": _ratio(tally.trapped, tally.trap_pool),
        "wrong_among_answered": _ratio(tally.answered_wrong, tally.answered),
        "stale_among_answered": _ratio(tally.stale, tally.stale_answered),
    }


def _interval(values: Sequence[float | None]) -> tuple[float | None, float | None]:
    """The 2.5% and 97.5% values, as CompactBench picks them. Undefined if any value is."""
    defined = [value for value in values if value is not None]
    if len(defined) < len(values) or not defined:
        return None, None
    ordered = sorted(defined)
    last = len(ordered) - 1
    return ordered[int(0.025 * last)], ordered[int(0.975 * last)]


def _estimate(point: Fraction | None, resampled: Sequence[float | None]) -> Estimate:
    low, high = _interval(resampled)
    return {"point": _float(point), "low": low, "high": high}


type _Bootstrap = dict[str, dict[str, list[float | None]]]
"""Per arm and statistic, its value on each of the run's 1,000 resampled case lists."""


def _bootstrap(run: Run) -> _Bootstrap:
    """Resample whole cases once per run; every statistic of the run uses the same resamples."""
    empty = _tally(())
    per_case: dict[str, dict[str, _Tally]] = {}
    for arm, traces in run.arms.items():
        by_case: dict[str, list[Trace]] = defaultdict(list)
        for trace in traces:
            by_case[trace.case_id].append(trace)
        per_case[arm] = {case_id: _tally(group) for case_id, group in by_case.items()}
    rng = random.Random(BOOTSTRAP_SEED)
    resamples = [rng.choices(run.cases, k=len(run.cases)) for _ in range(BOOTSTRAP_RESAMPLES)]
    boot: _Bootstrap = {arm: {name: [] for name in STATISTICS} for arm in run.arms}
    for cases in resamples:
        for arm in run.arms:
            stats = _statistics(_merge(per_case[arm].get(case_id, empty) for case_id in cases))
            for name in STATISTICS:
                boot[arm][name].append(stats[name])
    return boot


def _difference(a: Sequence[float | None], b: Sequence[float | None]) -> list[float | None]:
    return [None if x is None or y is None else x - y for x, y in zip(a, b, strict=True)]


@dataclass(frozen=True)
class _StateTally:
    questions: int = 0
    correct: int = 0
    searched: int = 0
    searches: int = 0


def _by_state(
    traces: Iterable[Trace], states: SummaryStates
) -> tuple[dict[State, _StateTally], int]:
    """Per summary state, the arm's question, correct and search counts; and questions with none."""
    tallies: dict[State, _StateTally] = {state: _StateTally() for state in STATES}
    without_state = 0
    for trace in traces:
        state = states.states.get(question_key(trace))
        if state is None:
            without_state += 1
            continue
        tally = tallies[state]
        tallies[state] = _StateTally(
            questions=tally.questions + 1,
            correct=tally.correct + is_correct(trace),
            searched=tally.searched + (searches(trace) > 0),
            searches=tally.searches + searches(trace),
        )
    return tallies, without_state


# --- Summary ---------------------------------------------------------------------------------


def _arm_summary(
    arm: str, traces: Sequence[Trace], boot: _Bootstrap, states: SummaryStates
) -> dict[str, Any]:
    tally = _tally(traces)
    point = _point(traces)
    families = family_scores(traces)
    n = len(traces)
    correct = sum(is_correct(trace) for trace in traces)
    usable = sum(is_usable(trace) for trace in traces)
    total_tokens = sum(tokens(trace) for trace in traces)
    total_usd = sum(trace.usd for trace in traces)
    by_state, without_state = _by_state(traces, states)
    searching = arm in SEARCH_ARMS
    return {
        "questions": n,
        "score": _estimate(point["score"], boot[arm]["score"]),
        "stale_rate": {
            **_estimate(point["stale_rate"], boot[arm]["stale_rate"]),
            "stale": tally.stale,
            "questions": tally.stale_pool,
        },
        "trap_rate": {
            **_estimate(point["trap_rate"], boot[arm]["trap_rate"]),
            "trapped": tally.trapped,
            "questions": tally.trap_pool,
        },
        "wrong_among_answered": {
            **_estimate(point["wrong_among_answered"], boot[arm]["wrong_among_answered"]),
            "wrong": tally.answered_wrong,
            "answered": tally.answered,
        },
        "stale_among_answered": {
            **_estimate(point["stale_among_answered"], boot[arm]["stale_among_answered"]),
            "stale": tally.stale,
            "answered": tally.stale_answered,
        },
        "usable": {"share": _float(_ratio(usable, n)), "usable": usable, "questions": n},
        "correct": correct,
        "tokens_per_question": total_tokens / n,
        "usd_total": total_usd,
        "usd_per_question": total_usd / n,
        "usd_per_correct": total_usd / correct if correct else None,
        "by_cycle": [
            {
                "cycle": cycle,
                "questions": len(group),
                "score": score(group),
            }
            for cycle in sorted({trace.cycle for trace in traces})
            for group in [[t for t in traces if t.cycle == cycle]]
        ],
        "by_family": {
            family: {
                "questions": len(group),
                "counted": len(counted(scored(t) for t in group)),
                "score": float(families[family]),
            }
            for family in FAMILIES
            for group in [[t for t in traces if t.family == family]]
        },
        "by_state": {
            state: {
                "questions": s.questions,
                "correct": s.correct,
                "recovery_rate": _float(_ratio(s.correct, s.questions)),
                **(
                    {
                        "searched": s.searched,
                        "search_rate": _float(_ratio(s.searched, s.questions)),
                        "searches": s.searches,
                        "search_count": _float(_ratio(s.searches, s.questions)),
                    }
                    if searching
                    else {}
                ),
            }
            for state, s in by_state.items()
        },
        "without_state": without_state,
    }


def _run_summary(run: Run, states: SummaryStates) -> dict[str, Any]:
    boot = _bootstrap(run)
    arms = list(run.arms)
    points = {arm: _point(traces) for arm, traces in run.arms.items()}
    differences: list[dict[str, Any]] = []
    for j, a in enumerate(arms):
        for b in arms[:j]:
            entry: dict[str, Any] = {"a": a, "b": b}
            for name in STATISTICS:
                pa, pb = points[a][name], points[b][name]
                entry[name] = _estimate(
                    None if pa is None or pb is None else pa - pb,
                    _difference(boot[a][name], boot[b][name]),
                )
            differences.append(entry)
    return {
        "model": run.model,
        "effort": run.effort,
        "run_ids": list(run.run_ids),
        "cases": list(run.cases),
        "questions": sum(len(traces) for traces in run.arms.values()),
        "arms": {arm: _arm_summary(arm, traces, boot, states) for arm, traces in run.arms.items()},
        "differences": differences,
        "cycle_differences": _cycle_differences(run),
    }


CYCLE_PAIRS = (("search", "summary-big"), ("search", "summary"))
"""The paired score differences given per cycle, an analysis added after the plan (PLAN.md,
Deviations): whether search's lead over each summary depends on how many compactions came first."""


def _cycle_differences(run: Run) -> list[dict[str, Any]]:
    """Each `CYCLE_PAIRS` difference in score at each cycle, paired by case, with its interval.
    Each cycle is bootstrapped on its own, over the cases with a trace at that cycle."""
    out: list[dict[str, Any]] = []
    for cycle in sorted({t.cycle for traces in run.arms.values() for t in traces}):
        arms = {
            arm: group
            for arm, traces in run.arms.items()
            if (group := tuple(t for t in traces if t.cycle == cycle))
        }
        cases = {t.case_id for group in arms.values() for t in group}
        at_cycle = Run(
            run.model, run.effort, run.run_ids, tuple(c for c in run.cases if c in cases), arms
        )
        boot = _bootstrap(at_cycle)
        for a, b in CYCLE_PAIRS:
            if a in arms and b in arms:
                out.append(
                    {
                        "cycle": cycle,
                        "a": a,
                        "b": b,
                        "questions": len(arms[a]),
                        "score": _estimate(
                            exact_score(arms[a]) - exact_score(arms[b]),
                            _difference(boot[a]["score"], boot[b]["score"]),
                        ),
                    }
                )
    return out


def _difference_entry(summary: dict[str, Any], a: str, b: str, name: str) -> Estimate | None:
    for entry in summary["differences"]:
        if (entry["a"], entry["b"]) == (a, b):
            return entry[name]
    return None


def _flip(first: SummaryStates, second: SummaryStates, run: Run) -> dict[str, Any]:
    """The share of questions with a state in both `summary` runs whose state differs."""
    families = {question_key(t): t.family for t in run.arms.get("summary", ())}
    both = sorted(first.states.keys() & second.states.keys())

    def rate(keys: list[QuestionKey]) -> dict[str, Any]:
        flipped = sum(first.states[key] != second.states[key] for key in keys)
        return {
            "questions": len(keys),
            "flipped": flipped,
            "rate": _float(_ratio(flipped, len(keys))),
        }

    return {
        **rate(both),
        "by_family": {
            family: rate([key for key in both if families[key] == family]) for family in FAMILIES
        },
    }


def _shared_side(traces: Sequence[Trace], searching: bool) -> dict[str, Any]:
    searched = sum(searches(t) > 0 for t in traces)
    return {
        "score": score(traces) if traces else None,
        "search_rate": _float(_ratio(searched, len(traces))) if searching else None,
    }


def _shared(main: Run, second: Run) -> dict[str, Any]:
    """Main-run and second-model results on the questions both runs answered, per arm."""
    out: dict[str, Any] = {}
    for arm, second_traces in second.arms.items():
        keys = {question_key(t) for t in second_traces}
        main_traces = [t for t in main.arms.get(arm, ()) if question_key(t) in keys]
        shared_keys = {question_key(t) for t in main_traces}
        second_shared = [t for t in second_traces if question_key(t) in shared_keys]

        searching = arm in SEARCH_ARMS
        out[arm] = {
            "questions": len(shared_keys),
            "main": _shared_side(main_traces, searching),
            "second_model": _shared_side(second_shared, searching),
        }
    return out


def _shared_all(main: Run, second: Run, third: Run) -> dict[str, Any]:
    """The three models' results on the questions all three answered, per arm. The third model's
    arms are the second model's, so the arms come from the third."""
    out: dict[str, Any] = {}
    for arm, third_traces in third.arms.items():
        runs = (main.arms.get(arm, ()), second.arms.get(arm, ()), third_traces)
        key_sets = [{question_key(t) for t in traces} for traces in runs]
        keys = key_sets[0] & key_sets[1] & key_sets[2]
        searching = arm in SEARCH_ARMS
        sides = [
            _shared_side([t for t in traces if question_key(t) in keys], searching)
            for traces in runs
        ]
        out[arm] = {
            "questions": len(keys),
            "main": sides[0],
            "second_model": sides[1],
            "third_model": sides[2],
        }
    return out


# --- Hypotheses ------------------------------------------------------------------------------


def _excludes_zero(estimate: Estimate | None, sign: int) -> bool:
    """Both interval ends, and the point estimate, are strictly on the `sign` side of zero."""
    if estimate is None:
        return False
    values = [estimate["point"], estimate["low"], estimate["high"]]
    return all(value is not None and value * sign > 0 for value in values)


def _less(a: Fraction | float | None, b: Fraction | float | None) -> bool:
    return a is not None and b is not None and a < b


def _hypotheses(main: Run, summary: dict[str, Any], states: SummaryStates) -> list[dict[str, Any]]:
    arms = summary["arms"]

    def arm_score(arm: str) -> Fraction | None:
        return exact_score(main.arms[arm]) if arm in main.arms else None

    # 1. search beats summary on score.
    h1_diff = _difference_entry(summary, "search", "summary", "score")
    h1 = [
        {
            "test": "score(search) - score(summary) > 0",
            "met": _less(0.0, (h1_diff or {}).get("point")),
        },
        {"test": "its 95% interval excludes zero", "met": _excludes_zero(h1_diff, +1)},
    ]

    # 2. Searching fixes missing far more than misled.
    by_state, _ = _by_state(main.arms.get("search", ()), states)
    missing, misled = by_state["missing"], by_state["misled"]
    recovery_missing = _ratio(missing.correct, missing.questions)
    recovery_misled = _ratio(misled.correct, misled.questions)
    rate_missing = _ratio(missing.searched, missing.questions)
    rate_misled = _ratio(misled.searched, misled.questions)
    h2 = [
        {
            "test": "recovery rate on missing ≥ recovery rate on misled + 20 points",
            "met": recovery_missing is not None
            and recovery_misled is not None
            and recovery_missing - recovery_misled >= Fraction(1, 5),
        },
        {
            "test": "search rate on missing > search rate on misled",
            "met": _less(rate_misled, rate_missing),
        },
    ]

    # 3. search-nudged lowers the stale-answer rate and costs noticeably more.
    def stale(arm: str) -> Fraction | None:
        rate = arms.get(arm, {}).get("stale_rate")
        return _ratio(rate["stale"], rate["questions"]) if rate else None

    def mean_tokens(arm: str) -> Fraction | None:
        traces = main.arms.get(arm, ())
        return _ratio(sum(tokens(t) for t in traces), len(traces))

    h3_diff = _difference_entry(summary, "search-nudged", "search", "stale_rate")
    nudged_tokens, search_tokens = mean_tokens("search-nudged"), mean_tokens("search")
    h3 = [
        {
            "test": "stale-answer rate(search-nudged) < stale-answer rate(search)",
            "met": _less(stale("search-nudged"), stale("search")),
        },
        {
            "test": "the paired difference's 95% interval excludes zero",
            "met": _excludes_zero(h3_diff, -1),
        },
        {
            "test": "mean tokens per question(search-nudged) ≥ 1.25 x search's",
            "met": nudged_tokens is not None
            and search_tokens is not None
            and nudged_tokens >= Fraction(5, 4) * search_tokens,
        },
    ]

    # 4. summary-big closes part of the gap.
    h4 = [
        {
            "test": "score(summary-big) > score(summary)",
            "met": _less(arm_score("summary"), arm_score("summary-big")),
        },
        {
            "test": "score(summary-big) < score(ceiling)",
            "met": _less(arm_score("summary-big"), arm_score("ceiling")),
        },
    ]
    per_correct = {
        arm: arms[arm]["usd_per_correct"] if arm in arms else None
        for arm in ("search", "summary-big")
    }
    cheaper = None
    a, b = per_correct["search"], per_correct["summary-big"]
    if a is not None and b is not None and a != b:
        cheaper = "search" if a < b else "summary-big"

    def verdict(number: int, conditions: list[dict[str, Any]], **numbers: Any) -> dict[str, Any]:
        passed = all(condition["met"] for condition in conditions)
        return {
            "hypothesis": number,
            "verdict": "pass" if passed else "fail",
            "conditions": conditions,
            **numbers,
        }

    return [
        verdict(1, h1, score_difference=h1_diff),
        verdict(
            2,
            h2,
            recovery_rate={"missing": _float(recovery_missing), "misled": _float(recovery_misled)},
            search_rate={"missing": _float(rate_missing), "misled": _float(rate_misled)},
            questions={"missing": missing.questions, "misled": misled.questions},
        ),
        verdict(
            3,
            h3,
            stale_rate_difference=h3_diff,
            tokens_per_question={
                "search-nudged": _float(nudged_tokens),
                "search": _float(search_tokens),
            },
        ),
        verdict(
            4,
            h4,
            score={arm: _float(arm_score(arm)) for arm in ("summary", "summary-big", "ceiling")},
            usd_per_correct=per_correct,
            cheaper_per_correct=cheaper,
        ),
    ]


def summarize(
    main: Run,
    summary_rerun: Run | None = None,
    second_model: Run | None = None,
    third_model: Run | None = None,
) -> dict[str, Any]:
    """Everything the report states, from the main run and, if given, the other runs. The third
    model is an extra added after the plan; it is compared with the others and decides nothing.

    Summary states always come from the main run's `summary` arm. Hypotheses are judged on the
    main run only.
    """
    states = summary_states(main)
    main_summary = _run_summary(main, states)
    return {
        "main": main_summary,
        "summary_states": states.counts(),
        "flip": (
            _flip(states, summary_states(summary_rerun), main)
            if summary_rerun is not None
            else None
        ),
        "hypotheses": _hypotheses(main, main_summary, states),
        "second_model": _run_summary(second_model, states) if second_model else None,
        "shared_questions": _shared(main, second_model) if second_model else None,
        "third_model": _run_summary(third_model, states) if third_model else None,
        "shared_all": (
            _shared_all(main, second_model, third_model) if second_model and third_model else None
        ),
    }


def to_json(summary: dict[str, Any]) -> str:
    return json.dumps(summary, indent=2, ensure_ascii=False) + "\n"


# --- Markdown --------------------------------------------------------------------------------


def fmt_num(value: float | None, places: int = 3) -> str:
    return "n/a" if value is None else f"{value:.{places}f}"


def fmt_pct(value: float | None) -> str:
    return "n/a" if value is None else f"{100 * value:.1f}%"


def fmt_signed(value: float | None) -> str:
    return "n/a" if value is None else f"{value:+.3f}"


def fmt_usd(value: float | None) -> str:
    return "n/a" if value is None else f"${value:.4f}"


def fmt_interval(estimate: Estimate | None, show: Any = fmt_num) -> str:
    if estimate is None or estimate["low"] is None:
        return "n/a"
    return f"[{show(estimate['low'])}, {show(estimate['high'])}]"


def md_table(header: Sequence[str], rows: Iterable[Sequence[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join(" --- " for _ in header) + "|"]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return lines


def flip_note(flip: dict[str, Any] | None) -> str:
    """The sentence that goes next to every result that depends on summary state."""
    if flip is None:
        return (
            "Summary state is one sample per question; its flip rate is unknown until a second"
            " `summary` run is in."
        )
    return (
        f"Summary state is one sample per question: between two `summary` runs it changed on"
        f" {fmt_pct(flip['rate'])} of questions ({flip['flipped']} of {flip['questions']})."
    )


def run_line(run: dict[str, Any]) -> str:
    """The run's model, effort and cases, as one sentence."""
    return f"`{run['model']}` at effort `{run['effort']}`, {len(run['cases'])} cases."


def arms_table(run: dict[str, Any]) -> list[str]:
    """Each arm's score with its interval, usable share, stale-answer and trap rates and cost."""
    return md_table(
        [
            "Arm",
            "Questions",
            "Score",
            "95% interval",
            "Usable",
            "Stale-answer rate",
            "Trap rate",
            "Tokens / question",
            "$ / question",
            "$ / correct",
        ],
        (
            [
                f"`{arm}`",
                str(a["questions"]),
                fmt_num(a["score"]["point"]),
                fmt_interval(a["score"]),
                fmt_pct(a["usable"]["share"]),
                f"{fmt_pct(a['stale_rate']['point'])} of {a['stale_rate']['questions']}",
                f"{fmt_pct(a['trap_rate']['point'])} of {a['trap_rate']['questions']}",
                f"{a['tokens_per_question']:,.0f}",
                fmt_usd(a["usd_per_question"]),
                fmt_usd(a["usd_per_correct"]),
            ]
            for arm, a in run["arms"].items()
        ),
    )


def differences_table(run: dict[str, Any]) -> list[str]:
    """Every pair of arms' paired differences in score and stale-answer rate, with intervals."""
    return md_table(
        ["A - B", "Score", "95% interval", "Stale-answer rate", "95% interval"],
        (
            [
                f"`{d['a']}` - `{d['b']}`",
                fmt_num(d["score"]["point"]),
                fmt_interval(d["score"]),
                fmt_pct(d["stale_rate"]["point"]),
                fmt_interval(d["stale_rate"], fmt_pct),
            ]
            for d in run["differences"]
        ),
    )


def by_state_table(run: dict[str, Any]) -> list[str]:
    """Each arm's recovery rate by summary state, with the search arms' search rate and count."""
    rows: list[list[str]] = []
    for arm, a in run["arms"].items():
        for state in STATES:
            s = a["by_state"][state]
            rows.append(
                [
                    f"`{arm}`",
                    f"*{state}*",
                    str(s["questions"]),
                    fmt_pct(s.get("search_rate")) if arm in SEARCH_ARMS else "",
                    fmt_num(s.get("search_count"), 2) if arm in SEARCH_ARMS else "",
                    fmt_pct(s["recovery_rate"]),
                ]
            )
    return md_table(
        ["Arm", "Summary state", "Questions", "Search rate", "Search count", "Recovery rate"], rows
    )


def cycles_table(run: dict[str, Any]) -> list[str]:
    """Each arm's score at each cycle it was asked at."""
    arms: dict[str, Any] = run["arms"]
    cycles = sorted({c["cycle"] for a in arms.values() for c in a["by_cycle"]})
    return md_table(
        ["Arm"] + [f"Cycle {cycle}" for cycle in cycles],
        (
            [f"`{arm}`"]
            + [
                next((fmt_num(c["score"]) for c in a["by_cycle"] if c["cycle"] == cycle), "n/a")
                for cycle in cycles
            ]
            for arm, a in arms.items()
        ),
    )


def cycle_differences_table(runs: Sequence[dict[str, Any]]) -> list[str]:
    """Each run's paired `CYCLE_PAIRS` score differences at each cycle, with intervals."""
    header = ["Model", "Cycle", "Questions per arm"]
    for a, b in CYCLE_PAIRS:
        header += [f"`{a}` - `{b}`", "95% interval"]
    rows: list[list[str]] = []
    for run in runs:
        entries: list[dict[str, Any]] = run["cycle_differences"]
        for cycle in sorted({e["cycle"] for e in entries}):
            at = {(e["a"], e["b"]): e for e in entries if e["cycle"] == cycle}
            row = [f"`{run['model']}`", str(cycle), f"{next(iter(at.values()))['questions']:,}"]
            for pair in CYCLE_PAIRS:
                estimate = at[pair]["score"] if pair in at else None
                row += [
                    fmt_signed(None if estimate is None else estimate["point"]),
                    fmt_interval(estimate, fmt_signed),
                ]
            rows.append(row)
    return md_table(header, rows)


def answered_table(run: dict[str, Any]) -> list[str]:
    """Each arm's share of wrong and of stale answers among answers that commit to a value."""
    rows: list[list[str]] = []
    for arm, a in run["arms"].items():
        wrong, stale = a["wrong_among_answered"], a["stale_among_answered"]
        rows.append(
            [
                f"`{arm}`",
                f"{wrong['answered']:,}",
                f"{fmt_pct(wrong['point'])} ({wrong['wrong']:,})",
                fmt_interval(wrong, fmt_pct),
                f"{fmt_pct(stale['point'])} ({stale['stale']} of {stale['answered']})",
                fmt_interval(stale, fmt_pct),
            ]
        )
    return md_table(
        [
            "Arm",
            "Answered",
            "Wrong among answered",
            "95% interval",
            "Stale among answered",
            "95% interval",
        ],
        rows,
    )


def families_table(run: dict[str, Any]) -> list[str]:
    """Each arm's score in each family."""
    arms: dict[str, Any] = run["arms"]
    return md_table(
        ["Family"] + [f"`{arm}`" for arm in arms],
        (
            [family] + [fmt_num(a["by_family"][family]["score"]) for a in arms.values()]
            for family in FAMILIES
        ),
    )


def hypotheses_table(summary: dict[str, Any]) -> list[str]:
    """Each hypothesis's verdict and whether each of its conditions was met."""
    return md_table(
        ["Hypothesis", "Verdict", "Conditions"],
        (
            [
                str(h["hypothesis"]),
                f"**{h['verdict']}**",
                "; ".join(
                    f"{c['test']}: {'met' if c['met'] else 'not met'}" for c in h["conditions"]
                ),
            ]
            for h in summary["hypotheses"]
        ),
    )


def states_table(summary: dict[str, Any]) -> list[str]:
    """How many questions the first `summary` run put in each state, and how many have none."""
    states = summary["summary_states"]
    return md_table(
        ["State", "Questions"],
        [[f"*{state}*", str(states[state])] for state in STATES]
        + [
            ["abstention question (no state)", str(states["abstention"])],
            ["unusable `summary` answer (no state)", str(states["unusable"])],
        ],
    )


def _run_tables(title: str, run: dict[str, Any], flip: dict[str, Any] | None) -> list[str]:
    lines = [f"## {title}", "", run_line(run), "", *arms_table(run)]
    lines += ["", f"### {title}: paired differences", "", *differences_table(run)]
    lines += ["", f"### {title}: search behaviour by summary state", "", *by_state_table(run)]
    lines += ["", flip_note(flip)]
    lines += ["", f"### {title}: answers that commit to a value", "", *answered_table(run)]
    lines += ["", f"### {title}: score by cycle", "", *cycles_table(run)]
    lines += ["", f"### {title}: paired differences by cycle", ""]
    lines += cycle_differences_table([run])
    lines += ["", f"### {title}: score by family", "", *families_table(run)]
    return [*lines, ""]


def tables(summary: dict[str, Any]) -> str:
    """The summary as Markdown tables. Rounding happens here only. The flip rate is given next
    to every result that depends on summary state: hypothesis 2 and recovery by state."""
    flip = summary["flip"]
    lines = ["# Results", "", "Generated from traces by `backread_exp.analyze`. Do not edit.", ""]
    lines += ["## Hypotheses", "", *hypotheses_table(summary), ""]
    lines += [f"Hypothesis 2 depends on summary state. {flip_note(flip)}", ""]
    lines += ["## Summary state", "", *states_table(summary)]
    if flip is not None:
        lines += [
            "",
            f"Flip rate between the two `summary` runs: {fmt_pct(flip['rate'])} "
            f"({flip['flipped']} of {flip['questions']} questions).",
        ]
    lines += [""]
    lines += _run_tables("Main run", summary["main"], flip)
    if summary["second_model"] is not None:
        lines += _run_tables("Second model", summary["second_model"], flip)
    if summary.get("third_model") is not None:
        lines += _run_tables("Third model", summary["third_model"], flip)
    return "\n".join(lines)


# --- Command ---------------------------------------------------------------------------------


def write(summary: dict[str, Any], out_dir: Path) -> list[Path]:
    """Write `summary.json` and `tables.md` to `out_dir`; return their paths."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written = [out_dir / "summary.json", out_dir / "tables.md"]
    written[0].write_text(to_json(summary), encoding="utf-8")
    written[1].write_text(tables(summary), encoding="utf-8")
    return written


def manifest_case_order() -> list[str]:
    """PLAN.md's case order, read from the committed question-set manifest."""
    ranks = {entry.case_id: entry.case_rank for entry in read_manifest()}
    return sorted(ranks, key=ranks.__getitem__)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m backread_exp.analyze", description=__doc__)
    parser.add_argument("--main", nargs="+", type=Path, required=True, help="main run directories")
    parser.add_argument("--summary-rerun", nargs="+", type=Path, help="second `summary` run")
    parser.add_argument("--second-model", nargs="+", type=Path, help="second-model run")
    parser.add_argument("--third-model", nargs="+", type=Path, help="third-model run")
    parser.add_argument("--out", type=Path, default=Path("results"))
    args = parser.parse_args(argv)
    order = manifest_case_order()
    write(
        summarize(
            load_run(args.main, order),
            load_run(args.summary_rerun, order) if args.summary_rerun else None,
            load_run(args.second_model, order) if args.second_model else None,
            load_run(args.third_model, order) if args.third_model else None,
        ),
        args.out,
    )


if __name__ == "__main__":
    main()
