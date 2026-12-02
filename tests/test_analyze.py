"""Metrics from hand-computed fixture traces: every expected number is worked out in a comment.

The fixture has two cases and six questions per arm, in three families. Every score is the mean
over all eight families, so families with no question add a 0 to that mean.
"""

import random
import socket
from collections.abc import Iterator
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
from analysis_fixtures import trace

from backread_exp import analyze
from backread_exp.analyze import Run, make_run, summarize, summary_state
from backread_exp.model import Usage
from backread_exp.sample import case_order, read_manifest
from backread_exp.trace import Trace, TraceWriter

DO, NP, TC = "decision_override", "numeric_precision", "task_continuity"
ORDER = ["c2", "c3", "c1"]  # c3 has no traces; c2 comes before c1


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("analysis opened a network connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)


def main_traces() -> list[Trace]:
    """The six arms. Questions: c1/0/q1 DO, c1/0/q2 NP, c1/4/q3 DO (list), c1/4/q4 TC (abstention
    question), c2/0/q1 DO, c2/4/q2 NP. q1 and q3 offer stale answers, q2 offers traps."""
    q1s: dict[str, Any] = {"stale_possible": True}
    q2t: dict[str, Any] = {"trap_possible": True}
    q3: dict[str, Any] = {"format": "list", "stale_possible": True}
    q4: dict[str, Any] = {"expects_abstention": True, "format": "value"}
    none: dict[str, Any] = {"answer": None, "answered": False}
    floor = [
        trace("floor", "c1", 0, "q1", DO, 0, abstained=True, **q1s),
        trace("floor", "c1", 0, "q2", NP, 0, abstained=True, **q2t),
        trace("floor", "c1", 4, "q3", DO, 0, answer=[], **q3),
        trace("floor", "c1", 4, "q4", TC, 1, abstained=True, **q4),
        trace("floor", "c2", 0, "q1", DO, 0, abstained=True, **q1s),
        trace("floor", "c2", 4, "q2", NP, 0, stop_reason="max_tokens", **none, **q2t),
    ]
    summary = [
        trace("summary", "c1", 0, "q1", DO, 1, **q1s),  # held
        trace("summary", "c1", 0, "q2", NP, 0, answer="NOT_STATED", abstained=True, **q2t),
        trace("summary", "c1", 4, "q3", DO, 0, answer=[], **q3),  # missing: empty list
        trace("summary", "c1", 4, "q4", TC, 1, abstained=True, **q4),  # no state
        trace("summary", "c2", 0, "q1", DO, 0, stale=True, **q1s),  # misled
        trace("summary", "c2", 4, "q2", NP, 0, stop_reason="refusal", **none, **q2t),  # unusable
    ]
    big: dict[str, Any] = {"usd": 0.125}
    summary_big = [
        trace("summary-big", "c1", 0, "q1", DO, 1, **big, **q1s),
        trace("summary-big", "c1", 0, "q2", NP, 0, trapped=True, **big, **q2t),
        trace("summary-big", "c1", 4, "q3", DO, 0, answer=["x"], **big, **q3),
        trace("summary-big", "c1", 4, "q4", TC, 1, abstained=True, **big, **q4),
        trace("summary-big", "c2", 0, "q1", DO, 1, **big, **q1s),
        trace("summary-big", "c2", 4, "q2", NP, 0, **big, **q2t),
    ]
    s: dict[str, Any] = {"usage": Usage(80, 0, 10, 10), "usd": 0.25}  # 100 tokens
    search = [
        trace("search", "c1", 0, "q1", DO, 1, **s, **q1s),
        trace("search", "c1", 0, "q2", NP, 1, searches=1, **s, **q2t),
        trace("search", "c1", 4, "q3", DO, 0, answer=["y"], stale=True, searches=2, **s, **q3),
        trace("search", "c1", 4, "q4", TC, 0, answer="Friday", **s, **q4),
        trace("search", "c2", 0, "q1", DO, 0, stale=True, **s, **q1s),
        trace("search", "c2", 4, "q2", NP, 1, searches=4, **s, **q2t),  # 3 searches, 1 refused
    ]
    n: dict[str, Any] = {"usage": Usage(100, 0, 10, 15), "usd": 0.5}  # 125 tokens
    nudged = [
        trace("search-nudged", "c1", 0, "q1", DO, 1, searches=1, **n, **q1s),
        trace("search-nudged", "c1", 0, "q2", NP, 1, searches=1, **n, **q2t),
        trace("search-nudged", "c1", 4, "q3", DO, 0.5, answer=["x", "z"], searches=3, **n, **q3),
        trace("search-nudged", "c1", 4, "q4", TC, 1, abstained=True, **n, **q4),
        trace("search-nudged", "c2", 0, "q1", DO, 1, searches=2, **n, **q1s),
        trace("search-nudged", "c2", 4, "q2", NP, 1, searches=1, **n, **q2t),
    ]
    ceiling = [
        trace("ceiling", "c1", 0, "q1", DO, 1, **q1s),
        trace("ceiling", "c1", 0, "q2", NP, 1, **q2t),
        trace("ceiling", "c1", 4, "q3", DO, 1, answer=["x"], **q3),
        trace("ceiling", "c1", 4, "q4", TC, 1, abstained=True, **q4),
        trace("ceiling", "c2", 0, "q1", DO, 1, **q1s),
        trace("ceiling", "c2", 4, "q2", NP, 1, **q2t),
    ]
    return floor + summary + summary_big + search + nudged + ceiling


@pytest.fixture(scope="module")
def result() -> dict[str, Any]:
    return summarize(make_run(main_traces(), ORDER))


def arm(result: dict[str, Any], name: str) -> dict[str, Any]:
    return result["main"]["arms"][name]


def difference(result: dict[str, Any], a: str, b: str) -> dict[str, Any]:
    return next(d for d in result["main"]["differences"] if (d["a"], d["b"]) == (a, b))


def test_run_shape(result: dict[str, Any]) -> None:
    main = result["main"]
    assert main["cases"] == ["c2", "c1"]
    assert main["questions"] == 36
    assert list(main["arms"]) == list(analyze.ARMS)
    # Every later arm minus every earlier one: 15 pairs.
    assert len(main["differences"]) == 15


def test_scores(result: dict[str, Any]) -> None:
    # floor: every counted result is 0.
    assert arm(result, "floor")["score"]["point"] == 0.0
    # summary: DO (1, 0, 0) = 1/3; NP (0, unusable 0) = 0; TC's only question is a correct
    # abstention, not counted, so TC = 0. Over eight families: (1/3) / 8 = 1/24.
    assert arm(result, "summary")["score"]["point"] == float(Fraction(1, 24))
    # summary-big: DO (1, 0, 1) = 2/3; NP 0. (2/3) / 8 = 1/12.
    assert arm(result, "summary-big")["score"]["point"] == float(Fraction(1, 12))
    # search: DO (1, 0, 0) = 1/3; NP (1, 1) = 1; TC (wrong abstention counts) = 0. (4/3) / 8.
    assert arm(result, "search")["score"]["point"] == float(Fraction(1, 6))
    # search-nudged: DO (1, 0.5, 1) = 5/6; NP 1. (11/6) / 8 = 11/48.
    assert arm(result, "search-nudged")["score"]["point"] == float(Fraction(11, 48))
    # ceiling: DO 1, NP 1. 2/8.
    assert arm(result, "ceiling")["score"]["point"] == 0.25


def test_score_difference_and_interval(result: dict[str, Any]) -> None:
    # search - summary is 1/8 on the full run, on c1 alone (1.5/8 - 0.5/8) and on c2 alone
    # (1/8 - 0), so on every resample.
    d = difference(result, "search", "summary")["score"]
    assert d["point"] == 0.125
    assert d["low"] == pytest.approx(0.125)
    assert d["high"] == pytest.approx(0.125)


def test_stale_and_trap_rates(result: dict[str, Any]) -> None:
    # Stale pool: q1 at c1 and c2, q3. summary: only c2/q1 stale, so 1 of 3.
    assert arm(result, "summary")["stale_rate"] | {"low": None, "high": None} == {
        "point": float(Fraction(1, 3)),
        "low": None,
        "high": None,
        "stale": 1,
        "questions": 3,
    }
    assert arm(result, "search")["stale_rate"]["stale"] == 2
    assert arm(result, "search-nudged")["stale_rate"]["point"] == 0.0
    # nudged - search: c1 alone 0 - 1/2, c2 alone 0 - 1, so every resample is below zero.
    d = difference(result, "search-nudged", "search")["stale_rate"]
    assert d["point"] == float(Fraction(-2, 3))
    assert d["high"] is not None and d["high"] < 0
    # Trap pool: q2 at c1 and c2. summary-big is trapped once.
    assert arm(result, "summary-big")["trap_rate"]["point"] == 0.5
    assert arm(result, "summary-big")["trap_rate"]["questions"] == 2


def test_usable(result: dict[str, Any]) -> None:
    # floor: a max_tokens stop; summary: a refusal. Each 5 of 6.
    for name in ("floor", "summary"):
        assert arm(result, name)["usable"] == {
            "share": float(Fraction(5, 6)),
            "usable": 5,
            "questions": 6,
        }
    assert arm(result, "ceiling")["usable"]["usable"] == 6


def test_tokens_and_dollars(result: dict[str, Any]) -> None:
    search = arm(result, "search")
    assert search["tokens_per_question"] == 100
    assert search["usd_total"] == 1.5
    # Correct: c1/q1, c1/q2, c2/q2. 1.5 / 3.
    assert search["correct"] == 3
    assert search["usd_per_correct"] == 0.5
    # summary-big: correct c1/q1, c1/q4 (a correct abstention scores 1), c2/q1. 0.75 / 3.
    assert arm(result, "summary-big")["usd_per_correct"] == 0.25
    # floor: nothing correct but the abstention question; ceiling cost nothing.
    assert arm(result, "ceiling")["usd_per_correct"] == 0.0
    assert arm(result, "search-nudged")["tokens_per_question"] == 125


def test_summary_states(result: dict[str, Any]) -> None:
    assert result["summary_states"] == {
        "held": 1,
        "missing": 2,
        "misled": 1,
        "abstention": 1,
        "unusable": 1,
    }


def test_search_behaviour_by_state(result: dict[str, Any]) -> None:
    assert arm(result, "search")["without_state"] == 2
    assert arm(result, "search")["by_state"] == {
        "held": {
            "questions": 1,
            "correct": 1,
            "recovery_rate": 1.0,
            "searched": 0,
            "search_rate": 0.0,
            "searches": 0,
            "search_count": 0.0,
        },
        # c1/q2 searched once and was right; c1/q3 searched twice and was wrong.
        "missing": {
            "questions": 2,
            "correct": 1,
            "recovery_rate": 0.5,
            "searched": 2,
            "search_rate": 1.0,
            "searches": 3,
            "search_count": 1.5,
        },
        "misled": {
            "questions": 1,
            "correct": 0,
            "recovery_rate": 0.0,
            "searched": 0,
            "search_rate": 0.0,
            "searches": 0,
            "search_count": 0.0,
        },
    }
    # Partial credit is not "correct", and arms without the tool carry no search fields.
    assert arm(result, "search-nudged")["by_state"]["missing"]["correct"] == 1
    assert arm(result, "summary-big")["by_state"]["held"] == {
        "questions": 1,
        "correct": 1,
        "recovery_rate": 1.0,
    }


def test_refused_calls_are_not_searches() -> None:
    assert analyze.searches(trace("search", "c", 0, "k", DO, 1, searches=4)) == 3


def test_an_unusable_answer_scores_zero_and_is_counted() -> None:
    # Cut off by max_tokens, though the scorer read a right answer: it counts as a 0, not a 1.
    cut_off = trace("summary", "c1", 0, "q1", DO, 1, stop_reason="max_tokens")
    assert not analyze.is_correct(cut_off)
    assert analyze.family_scores([cut_off])[DO] == 0
    a = summarize(make_run([cut_off], ORDER))["main"]["arms"]["summary"]
    assert (a["score"]["point"], a["correct"], a["by_family"][DO]["counted"]) == (0.0, 0, 1)


def test_case_order_comes_from_the_manifest() -> None:
    # The manifest's ranks agree with PLAN.md's rule, applied to every case id in it.
    order = analyze.manifest_case_order()
    assert len(order) == 48
    assert order == case_order({entry.case_id for entry in read_manifest()})


def test_by_cycle_and_family(result: dict[str, Any]) -> None:
    search = arm(result, "search")
    # Cycle 0: DO (1, 0) = 0.5, NP 1, so 1.5/8. Cycle 4: DO 0, NP 1, TC 0, so 1/8.
    assert search["by_cycle"] == [
        {"cycle": 0, "questions": 3, "score": 0.1875},
        {"cycle": 4, "questions": 3, "score": 0.125},
    ]
    families = search["by_family"]
    assert list(families) == list(analyze.FAMILIES)
    assert families[DO] == {"questions": 3, "counted": 3, "score": float(Fraction(1, 3))}
    assert families[NP] == {"questions": 2, "counted": 2, "score": 1.0}
    assert families[TC] == {"questions": 1, "counted": 1, "score": 0.0}
    assert families["buried_constraint"] == {"questions": 0, "counted": 0, "score": 0.0}
    # A correct abstention is not counted.
    assert arm(result, "ceiling")["by_family"][TC] == {"questions": 1, "counted": 0, "score": 0.0}


def test_wrong_and_stale_among_answered(result: dict[str, Any]) -> None:
    # search answers all six (the abstention question with "Friday"); wrong on c1/q3, c1/q4 and
    # c2/q1, so 3 of 6. Its stale pool (q1 twice, q3) is all answered, 2 stale: 2 of 3.
    search = arm(result, "search")
    assert search["wrong_among_answered"] | {"low": None, "high": None} == {
        "point": 0.5,
        "low": None,
        "high": None,
        "wrong": 3,
        "answered": 6,
    }
    assert search["stale_among_answered"]["point"] == float(Fraction(2, 3))
    # summary abstains on c1/q2, c1/q3 (an empty list) and q4, and c2/q2 is unusable: it
    # answers c1/q1 (right) and c2/q1 (stale), so 1 of 2 wrong and 1 of 2 stale, against the
    # plan's stale-answer rate of 1 of 3.
    summary = arm(result, "summary")
    assert summary["wrong_among_answered"]["answered"] == 2
    assert summary["wrong_among_answered"]["point"] == 0.5
    assert summary["stale_among_answered"]["point"] == 0.5
    assert summary["stale_rate"]["point"] == float(Fraction(1, 3))
    # floor never commits to an answer, so both are undefined.
    assert arm(result, "floor")["wrong_among_answered"]["point"] is None
    # search-nudged's partial credit on q3 is wrong: 1 of 5 answered.
    assert arm(result, "search-nudged")["wrong_among_answered"]["point"] == 0.2
    assert "wrong_among_answered" in difference(result, "search-nudged", "search")


def test_cycle_differences(result: dict[str, Any]) -> None:
    # search - summary-big. Cycle 0: search DO (1, 0) = 0.5 and NP 1, so 1.5/8; summary-big DO
    # (1, 1) = 1 and NP 0, so 1/8: 0.5/8. Cycle 4: search NP 1 (DO 0, TC 0), so 1/8;
    # summary-big DO 0, NP 0, TC not counted, so 0: 1/8.
    entries = result["main"]["cycle_differences"]
    big = {e["cycle"]: e for e in entries if e["b"] == "summary-big"}
    assert big[0]["score"]["point"] == 0.0625
    assert big[4]["score"]["point"] == 0.125
    assert {e["questions"] for e in entries} == {3}
    assert {(e["a"], e["b"]) for e in entries} == set(analyze.CYCLE_PAIRS)


def test_hypotheses_pass(result: dict[str, Any]) -> None:
    h = {item["hypothesis"]: item for item in result["hypotheses"]}
    assert [h[n]["verdict"] for n in (1, 2, 3, 4)] == ["pass"] * 4
    # 2: recovery 1/2 on missing against 0 on misled; search rate 1 against 0.
    assert h[2]["recovery_rate"] == {"missing": 0.5, "misled": 0.0}
    assert h[2]["search_rate"] == {"missing": 1.0, "misled": 0.0}
    # 3: 125 tokens is exactly 1.25 x 100, which is "at least".
    assert h[3]["tokens_per_question"] == {"search-nudged": 125.0, "search": 100.0}
    # 4: 1/24 < 1/12 < 1/4; summary-big is cheaper per correct answer.
    assert h[4]["cheaper_per_correct"] == "summary-big"
    assert h[4]["usd_per_correct"] == {"search": 0.5, "summary-big": 0.25}


def verdicts(traces: list[Trace]) -> dict[int, str]:
    out = summarize(make_run(traces, ORDER))["hypotheses"]
    return {item["hypothesis"]: item["verdict"] for item in out}


def test_hypothesis_3_fails_just_below_the_token_ratio() -> None:
    traces = [
        replace(t, usage=Usage(100, 0, 10, 14)) if t.arm == "search-nudged" else t
        for t in main_traces()
    ]
    assert verdicts(traces)[3] == "fail"


def test_hypothesis_2_fails_when_no_question_is_misled() -> None:
    # Make the one misled question held instead: the misled rates are undefined.
    traces = [
        replace(t, result=t.result.model_copy(update={"score": 1.0, "stale": False}))
        if (t.arm, t.case_id, t.question_key) == ("summary", "c2", "q1")
        else t
        for t in main_traces()
    ]
    assert verdicts(traces)[2] == "fail"


def test_every_hypothesis_fails_without_its_arms() -> None:
    only_summary = [t for t in main_traces() if t.arm == "summary"]
    assert set(verdicts(only_summary).values()) == {"fail"}


def test_hypothesis_1_needs_the_interval_clear_of_zero() -> None:
    # Make c2 favour summary: search wrong on c2/q2 (NP), summary right on c2/q1 (DO).
    # Full run: search DO 1/3, NP 1/2 -> (5/6)/8; summary DO 2/3 -> (2/3)/8. Point > 0, but
    # a resample of c2 alone has search 0 and summary 1/8.
    def change(t: Trace) -> Trace:
        if (t.arm, t.case_id, t.question_key) == ("search", "c2", "q2"):
            return replace(t, result=t.result.model_copy(update={"score": 0.0}))
        if (t.arm, t.case_id, t.question_key) == ("summary", "c2", "q1"):
            return replace(t, result=t.result.model_copy(update={"score": 1.0, "stale": False}))
        return t

    out = summarize(make_run([change(t) for t in main_traces()], ORDER))
    d = difference(out, "search", "summary")["score"]
    assert d["point"] == float(Fraction(5, 48) - Fraction(4, 48))
    assert d["low"] is not None and d["low"] < 0
    assert out["hypotheses"][0]["verdict"] == "fail"


def test_summary_state_rules() -> None:
    assert summary_state(trace("summary", "c", 0, "k", DO, 1)) == "held"
    # A multi answer that selects nothing is missing; the scorer doesn't mark it abstained.
    assert summary_state(trace("summary", "c", 0, "k", DO, 0, answer=[], format="multi")) == (
        "missing"
    )
    assert summary_state(trace("summary", "c", 0, "k", DO, 0.5, answer=["A", "B"])) == "misled"
    assert summary_state(trace("summary", "c", 0, "k", DO, 0, trapped=True)) == "misled"
    unusable = trace("summary", "c", 0, "k", DO, 0, answer=None, answered=False)
    assert summary_state(unusable) is None
    # Even a usable-looking answer is unusable when the reply was cut off.
    assert summary_state(trace("summary", "c", 0, "k", DO, 1, stop_reason="max_tokens")) is None
    assert summary_state(trace("summary", "c", 0, "k", DO, 1, expects_abstention=True)) is None


def rerun() -> Run:
    """A second `summary` run: c1/q2 is now held, and c2/q2 is usable but wrong."""
    traces = [t for t in main_traces() if t.arm == "summary"]
    changed: list[Trace] = []
    for t in traces:
        if (t.case_id, t.question_key) == ("c1", "q2"):
            t = trace("summary", "c1", 0, "q2", NP, 1, trap_possible=True)
        elif (t.case_id, t.question_key) == ("c2", "q2"):
            t = trace("summary", "c2", 4, "q2", NP, 0, trap_possible=True)
        changed.append(t)
    return make_run(changed, ORDER)


def test_flip_rate() -> None:
    # States in both runs: c1/q1, c1/q2, c1/q3, c2/q1 (c2/q2 had none in the first run).
    # Only c1/q2 changed, missing to held.
    flip = summarize(make_run(main_traces(), ORDER), summary_rerun=rerun())["flip"]
    assert flip["questions"] == 4
    assert flip["flipped"] == 1
    assert flip["rate"] == 0.25
    assert flip["by_family"][DO] == {"questions": 3, "flipped": 0, "rate": 0.0}
    assert flip["by_family"][NP] == {"questions": 1, "flipped": 1, "rate": 1.0}
    assert flip["by_family"]["buried_constraint"] == {"questions": 0, "flipped": 0, "rate": None}


def second_model() -> Run:
    """Sonnet on two cycle-4 questions in two arms, one search each, all right."""
    return make_run(
        [
            trace(a, c, 4, k, f, 1, model="sonnet", searches=1 if a == "search" else 0)
            for a in ("summary", "search")
            for c, k, f in (("c1", "q3", DO), ("c2", "q2", NP))
        ],
        ORDER,
    )


def test_second_model_and_shared_questions() -> None:
    out = summarize(make_run(main_traces(), ORDER), second_model=second_model())
    second = out["second_model"]
    assert second["model"] == "sonnet"
    assert list(second["arms"]) == ["summary", "search"]
    assert second["arms"]["search"]["score"]["point"] == 0.25
    # States come from the main run: c1/q3 was missing, c2/q2 has none.
    assert second["arms"]["search"]["by_state"]["missing"]["questions"] == 1
    assert second["arms"]["search"]["without_state"] == 1
    # The main run on the same two questions: search wrong on c1/q3 (DO 0), right on c2/q2.
    assert out["shared_questions"]["search"] == {
        "questions": 2,
        "main": {"score": 0.125, "search_rate": 1.0},
        "second_model": {"score": 0.25, "search_rate": 1.0},
    }
    assert out["shared_questions"]["summary"]["main"]["search_rate"] is None
    # Hypotheses are judged on the main run only.
    assert [h["verdict"] for h in out["hypotheses"]] == ["pass"] * 4


def test_third_model_beside_the_other_two() -> None:
    third = make_run(
        [
            trace(a, c, 4, k, f, 1, model="opus", searches=0)
            for a in ("summary", "search")
            for c, k, f in (("c1", "q3", DO), ("c2", "q2", NP))
        ],
        ORDER,
    )
    out = summarize(make_run(main_traces(), ORDER), second_model=second_model(), third_model=third)
    assert out["third_model"]["model"] == "opus"
    assert out["shared_all"]["search"] == {
        "questions": 2,
        "main": {"score": 0.125, "search_rate": 1.0},
        "second_model": {"score": 0.25, "search_rate": 1.0},
        "third_model": {"score": 0.25, "search_rate": 0.0},
    }
    assert [h["verdict"] for h in out["hypotheses"]] == ["pass"] * 4
    alone = summarize(make_run(main_traces(), ORDER))
    assert alone["third_model"] is None and alone["shared_all"] is None


def test_interval_picks_indexes_24_and_974() -> None:
    values: list[float | None] = [float(i) for i in range(1000)]
    random.Random(0).shuffle(values)
    assert analyze._interval(values) == (24.0, 974.0)  # pyright: ignore[reportPrivateUsage]
    assert analyze._interval([*values[:-1], None]) == (None, None)  # pyright: ignore[reportPrivateUsage]


def test_bootstrap_resamples_whole_cases_with_the_plan_seed() -> None:
    # One question per case, scores 0 and 1: each resample's score is (share of c1) / 8.
    traces = [trace("summary", "c2", 0, "q", DO, 0), trace("summary", "c1", 0, "q", DO, 1)]
    out = summarize(make_run(traces, ORDER))
    rng = random.Random(20261128)
    samples = sorted(rng.choices(["c2", "c1"], k=2).count("c1") / 2 / 8 for _ in range(1000))
    estimate = out["main"]["arms"]["summary"]["score"]
    assert (estimate["low"], estimate["high"]) == (samples[24], samples[974])


def shuffled(traces: list[Trace]) -> Iterator[Trace]:
    order = list(traces)
    random.Random(1).shuffle(order)
    return iter(order)


def test_output_is_deterministic(tmp_path: Path) -> None:
    first = summarize(make_run(main_traces(), ORDER), rerun(), second_model())
    second = summarize(make_run(shuffled(main_traces()), ORDER), rerun(), second_model())
    assert analyze.to_json(first) == analyze.to_json(second)
    analyze.write(first, tmp_path / "a")
    analyze.write(second, tmp_path / "b")
    for name in ("summary.json", "tables.md"):
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()


def test_tables(result: dict[str, Any]) -> None:
    text = analyze.tables(result)
    assert "| 1 | **pass** |" in text
    assert "| `search` | 6 | 0.167 |" in text
    assert "| `search` | *missing* | 2 | 100.0% | 1.50 | 50.0% |" in text
    assert "Flip rate" not in text


def test_runs_refuse_mixed_or_duplicate_traces() -> None:
    one = trace("summary", "c1", 0, "q1", DO, 1)
    with pytest.raises(ValueError, match="two traces"):
        make_run([one, one], ORDER)
    with pytest.raises(ValueError, match="one reader model"):
        make_run([one, trace("search", "c1", 0, "q1", DO, 1, model="other")], ORDER)
    with pytest.raises(ValueError, match="not in the case order"):
        make_run([trace("summary", "c9", 0, "q1", DO, 1)], ORDER)
    with pytest.raises(ValueError, match="unknown family"):
        make_run([trace("summary", "c1", 0, "q1", "mixed", 1)], ORDER)


def test_command_reads_run_directories(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The main run split over two directories, as a reused pilot plus the rest would be.
    traces = main_traces()
    for name, part in (("pilot", traces[:18]), ("rest", traces[18:])):
        with TraceWriter(tmp_path / name) as writer:
            writer.store_context("")
            for t in part:
                writer.write(replace(t, context_ref=writer.store_context("")))
    monkeypatch.setattr(analyze, "manifest_case_order", lambda: ORDER)
    out = tmp_path / "results"
    analyze.main(["--main", str(tmp_path / "pilot"), str(tmp_path / "rest"), "--out", str(out)])
    expected = summarize(make_run(traces, ORDER))
    assert (out / "summary.json").read_text() == analyze.to_json(expected)
    assert (out / "tables.md").read_text() == analyze.tables(expected)
