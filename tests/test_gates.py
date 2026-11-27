"""The five pilot gates, each at its threshold and just past it, and the harness hash."""

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from analysis_fixtures import reply, trace

from backread_exp import gates
from backread_exp.analyze import ARMS, FAMILIES, QuestionKey, make_run
from backread_exp.gates import (
    HARNESS_FILES,
    PILOT_MODEL,
    gates_passed,
    harness_hash,
    pilot_gates,
    saved_estimate,
)
from backread_exp.trace import Trace, TraceWriter

ORDER = ["c1", "c2"]
DO = "decision_override"
PILOT_QUESTIONS: list[QuestionKey] = [(ORDER[i % 2], 0, f"k{i:03}") for i in range(20)]


def arm_traces(arm: str, scores: list[tuple[str, float]], usd: float = 0.0) -> list[Trace]:
    """One pilot-model trace per (family, score), alternating cases, all at cycle 0."""
    return [
        trace(
            arm, ORDER[i % 2], 0, f"k{i:03}", family, value, started=i, usd=usd, model=PILOT_MODEL
        )
        for i, (family, value) in enumerate(scores)
    ]


def every_family(right: int, of: int) -> list[tuple[str, float]]:
    return [(f, 1.0 if i < right else 0.0) for f in FAMILIES for i in range(of)]


def ceiling_traces(scores: list[tuple[str, float]]) -> list[Trace]:
    """Ceiling traces where the first request per case and cycle writes the cache."""
    traces = arm_traces("ceiling", scores)
    first = {t.case_id: t for t in reversed(traces)}
    return [
        replace(t, replies=[reply(cache_read=0 if first[t.case_id] is t else 500)]) for t in traces
    ]


def pilot(**arms: list[Trace]) -> list[Trace]:
    """A passing pilot costing $6: the same 20 questions at $0.05 in every arm. Override arms
    by name."""
    base = {
        "floor": arm_traces("floor", [(DO, 0.0)] * 20, usd=0.05),
        "ceiling": [
            replace(t, usd=0.05)
            for t in ceiling_traces([(FAMILIES[i % 8], 1.0) for i in range(20)])
        ],
    }
    traces: list[Trace] = []
    for name in ARMS:
        key = name.replace("-", "_")
        if key in arms:
            traces += arms[key]
        elif name in base:
            traces += base[name]
        else:
            traces += arm_traces(name, [(DO, 1.0)] * 20, usd=0.05)
    return traces


def check(traces: list[Trace], estimate: float = 6.0) -> dict[str, Any]:
    return pilot_gates(make_run(traces, ORDER), estimate, "hash", PILOT_QUESTIONS)


def test_a_good_pilot_passes() -> None:
    result = check(pilot())
    assert {name: gate["pass"] for name, gate in result["gates"].items()} == {
        "floor": True,
        "ceiling": True,
        "usable": True,
        "caching": True,
        "cost": True,
    }
    assert result["pilot"]["pass"] is True
    assert result["pass"] is True
    assert result["harness_hash"] == "hash"
    assert result["cases"] == ["c1", "c2"]


@pytest.mark.parametrize(("right", "passes"), [(16, True), (17, False)])
def test_floor_gate_at_one_tenth(right: int, passes: bool) -> None:
    # 16 of 20 in one family is 4/5; over eight families, exactly 1/10.
    floor = arm_traces("floor", [(DO, 1.0)] * right + [(DO, 0.0)] * (20 - right), usd=0.05)
    gate = check(pilot(floor=floor))["gates"]["floor"]
    assert gate["pass"] is passes
    assert gate["score"] == right / 20 / 8


@pytest.mark.parametrize(("right", "passes"), [(7, True), (6, False)])
def test_ceiling_gate_needs_every_family_at_seven_tenths(right: int, passes: bool) -> None:
    # Ten questions per family, all right but one family with `right` of 10. 7/10 is exactly
    # the threshold, though 7 * 1.0 / 10 as a float is a hair below 0.7.
    scores = every_family(10, 10)
    scores = [(f, 0.0 if f == DO and i % 10 >= right else v) for i, (f, v) in enumerate(scores)]
    ceiling = ceiling_traces(scores)
    gate = check(pilot(ceiling=ceiling))["gates"]["ceiling"]
    assert gate["family_scores"][DO] == right / 10
    assert gate["pass"] is passes


def test_ceiling_gate_needs_the_overall_score() -> None:
    # Every family at 0.8: no family below 0.7, but 0.8 overall is below 0.88.
    ceiling = ceiling_traces(every_family(8, 10))
    gate = check(pilot(ceiling=ceiling))["gates"]["ceiling"]
    assert gate["score"] == 0.8
    assert gate["pass"] is False


@pytest.mark.parametrize(("unusable", "passes"), [(1, True), (2, False)])
def test_usable_gate_at_95_percent(unusable: int, passes: bool) -> None:
    search = arm_traces("search", [(DO, 1.0)] * 20, usd=0.05)
    search = [
        replace(t, replies=[reply("refusal")]) if i < unusable else t for i, t in enumerate(search)
    ]
    gate = check(pilot(search=search))["gates"]["usable"]
    assert gate["by_arm"]["search"]["usable"] == 20 - unusable
    assert gate["pass"] is passes


def test_every_arm_must_be_in_the_pilot() -> None:
    traces = [t for t in pilot() if t.arm != "summary-big"]
    result = check(traces)
    assert result["gates"]["usable"]["pass"] is False
    assert result["gates"]["usable"]["by_arm"]["summary-big"]["questions"] == 0
    assert result["pass"] is False


def with_ceiling_replies(change: Callable[[Trace], Trace]) -> list[Trace]:
    return [change(t) if t.arm == "ceiling" else t for t in pilot()]


def test_caching_gate_fails_on_a_later_request_without_cache_reads() -> None:
    last = pilot()[-1]  # the last ceiling question started last
    traces = with_ceiling_replies(
        lambda t: replace(t, replies=[reply()]) if t.question_key == last.question_key else t
    )
    gate = check(traces)["gates"]["caching"]
    assert gate["pass"] is False
    assert gate["without_cache_read"] == [
        {"case_id": last.case_id, "cycle": 0, "question_key": last.question_key, "reply": 0}
    ]
    # 20 ceiling questions in two cases: 20 requests, less the first of each case.
    assert gate["requests_checked"] == 18


def test_caching_gate_checks_a_retry_of_the_first_question() -> None:
    def retried(t: Trace) -> Trace:
        if t.question_key == "k000":
            return replace(t, replies=[reply(cache_read=0), reply(cache_read=0)])
        return t

    gate = check(with_ceiling_replies(retried))["gates"]["caching"]
    assert gate["without_cache_read"][0]["reply"] == 1
    assert gate["pass"] is False


def test_caching_gate_orders_questions_by_start_time() -> None:
    # The cache writer is the question that started first, wherever its line is.
    def reorder(t: Trace) -> Trace:
        return (
            replace(t, started_at=t.started_at.replace(year=2027))
            if t.question_key
            in (
                "k000",
                "k001",
            )
            else t
        )

    gate = check(with_ceiling_replies(reorder))["gates"]["caching"]
    assert gate["pass"] is False
    assert {miss["question_key"] for miss in gate["without_cache_read"]} == {"k000", "k001"}


def as_list_question(t: Trace, cache_read: int) -> Trace:
    return replace(
        t,
        result=t.result.model_copy(update={"format": "multi"}),
        replies=[reply(cache_read=cache_read)],
    )


def test_caching_gate_lets_the_first_request_of_each_answer_schema_write() -> None:
    # k002 and k004 (case c1) ask for a list: the first writes its own prefix, the second reads it.
    def lists(t: Trace) -> Trace:
        reads = {"k002": 0, "k004": 500}
        return as_list_question(t, reads[t.question_key]) if t.question_key in reads else t

    gate = check(with_ceiling_replies(lists))["gates"]["caching"]
    assert gate["pass"] is True
    assert gate["requests_checked"] == 17  # 20 requests, less the first of three prefixes


def test_caching_gate_fails_a_second_write_of_one_answer_schema() -> None:
    def lists(t: Trace) -> Trace:
        return as_list_question(t, 0) if t.question_key in ("k002", "k004") else t

    gate = check(with_ceiling_replies(lists))["gates"]["caching"]
    assert gate["pass"] is False
    assert [miss["question_key"] for miss in gate["without_cache_read"]] == ["k004"]


@pytest.mark.parametrize(
    ("estimate", "passes"),
    [(6.0, True), (4.0, True), (9.0, True), (3.99, False), (9.01, False)],
)
def test_cost_gate_within_one_and_a_half_times(estimate: float, passes: bool) -> None:
    # The pilot cost $6: 6 x 1.5 = 9, and 6 / 1.5 = 4, both inside.
    gate = check(pilot(), estimate)["gates"]["cost"]
    assert gate["measured_usd"] == pytest.approx(6.0)
    assert gate["pass"] is passes


def test_harness_hash_changes_with_any_harness_file(tmp_path: Path) -> None:
    for name in HARNESS_FILES:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(f"# {name}\n")
    before = harness_hash(tmp_path)
    assert before == harness_hash(tmp_path)
    (tmp_path / "src/backread_exp/arms.py").write_text("PROMPT = 'changed'\n")
    assert harness_hash(tmp_path) != before
    (tmp_path / "src/backread_exp/analyze.py").write_text("anything\n")
    assert harness_hash(tmp_path) == harness_hash(tmp_path)


def write_pilot(run_dir: Path, harness: str) -> None:
    """A passing pilot run directory, recorded as made under `harness`."""
    with TraceWriter(run_dir) as writer:
        ref = writer.store_context("")
        for t in pilot():
            writer.write(replace(t, context_ref=ref))
    (run_dir / "pilot-estimate.json").write_text(json.dumps({"total_usd": 6.0}))
    (run_dir / "run.json").write_text(json.dumps({"run_id": "pilot", "harness_hash": harness}))


@pytest.fixture
def pilot_setup(monkeypatch: pytest.MonkeyPatch) -> None:
    """The synthetic pilot's case order and questions in place of the real ones."""
    monkeypatch.setattr(gates, "manifest_case_order", lambda: ORDER)
    monkeypatch.setattr(gates, "pilot_questions", lambda: PILOT_QUESTIONS)


@pytest.mark.usefixtures("pilot_setup")
def test_command_writes_the_gates_file(tmp_path: Path) -> None:
    write_pilot(tmp_path / "pilot", harness_hash())
    out = tmp_path / "results" / "pilot-gates.json"
    gates.main(["--pilot", str(tmp_path / "pilot"), "--out", str(out)])
    written = json.loads(out.read_text())
    assert written["pass"] is True
    assert written["harness_hash"] == harness_hash()
    assert gates_passed(out, harness_hash())
    assert not gates_passed(out, "another harness")
    assert not gates_passed(tmp_path / "missing.json", harness_hash())
    # --estimate-usd overrides the saved estimate.
    gates.main(["--pilot", str(tmp_path / "pilot"), "--estimate-usd", "3", "--out", str(out)])
    assert not gates_passed(out, harness_hash())


@pytest.mark.usefixtures("pilot_setup")
def test_command_leaves_out_cases_after_the_pilot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write_pilot(tmp_path / "pilot", harness_hash())
    out = tmp_path / "pilot-gates.json"
    gates.main(["--pilot", str(tmp_path / "pilot"), "--out", str(out)])
    before = json.loads(out.read_text())
    capsys.readouterr()
    # The full run resumes the pilot's directory with a third case, costing far more.
    monkeypatch.setattr(gates, "PILOT_CASES", 2)
    monkeypatch.setattr(gates, "manifest_case_order", lambda: [*ORDER, "c3"])
    later = [replace(t, case_id="c3", usd=1.0) for t in pilot()]
    with TraceWriter(tmp_path / "pilot") as writer:
        ref = writer.store_context("")
        for t in later:
            writer.write(replace(t, context_ref=ref))
    gates.main(["--pilot", str(tmp_path / "pilot"), "--out", str(out)])
    assert json.loads(out.read_text()) == before
    assert f"  left out {len(later)} traces of cases after the first 2" in capsys.readouterr().out


@pytest.mark.usefixtures("pilot_setup")
def test_command_refuses_a_run_made_under_another_harness(tmp_path: Path) -> None:
    write_pilot(tmp_path / "current", harness_hash())
    write_pilot(tmp_path / "older", "0" * 64)
    out = tmp_path / "pilot-gates.json"
    for dirs in (["older"], ["current", "older"]):
        with pytest.raises(SystemExit, match=r"older was run under harness 000000000000, not"):
            gates.main(["--pilot", *(str(tmp_path / d) for d in dirs), "--out", str(out)])
        assert not out.exists()


@pytest.mark.usefixtures("pilot_setup")
@pytest.mark.parametrize(
    ("run_info", "refusal"),
    [(None, "is missing"), ("{not json", "is not a run's info"), ("[]", "is not a run's info")],
)
def test_command_refuses_a_run_without_readable_run_info(
    tmp_path: Path, run_info: str | None, refusal: str
) -> None:
    write_pilot(tmp_path / "pilot", harness_hash())
    path = tmp_path / "pilot" / "run.json"
    if run_info is None:
        path.unlink()
    else:
        path.write_text(run_info)
    out = tmp_path / "pilot-gates.json"
    with pytest.raises(SystemExit, match=rf"run\.json {refusal}"):
        gates.main(["--pilot", str(tmp_path / "pilot"), "--out", str(out)])
    assert not out.exists()


def test_saved_estimates_are_summed(tmp_path: Path) -> None:
    for name, usd in (("a", 0.25), ("b", 0.5)):
        (tmp_path / name).mkdir()
        (tmp_path / name / "pilot-estimate.json").write_text(json.dumps({"total_usd": usd}))
        # A full run that resumed the pilot's directory rewrote `estimate.json`; it isn't read.
        (tmp_path / name / "estimate.json").write_text(json.dumps({"total_usd": 40.0}))
    assert saved_estimate([tmp_path / "a", tmp_path / "b"]) == 0.75
    with pytest.raises(FileNotFoundError):
        saved_estimate([tmp_path])


@pytest.mark.parametrize("estimate", [0.0, -1.0])
def test_an_estimate_must_be_above_zero(estimate: float) -> None:
    with pytest.raises(ValueError, match="above zero"):
        check(pilot(), estimate)


def test_the_run_must_be_the_pilot_model_and_effort() -> None:
    result = check([replace(t, model="claude-sonnet-5-5") for t in pilot()])
    assert result["pilot"]["pass"] is False
    assert result["pass"] is False
    result = check([replace(t, effort="medium") for t in pilot()])
    assert result["pass"] is False


def test_every_arm_must_cover_exactly_the_pilot_questions() -> None:
    # An interrupted pilot: one search question never answered. Every gate still passes.
    traces = [t for t in pilot() if (t.arm, t.question_key) != ("search", "k019")]
    result = check(traces)
    assert all(gate["pass"] for gate in result["gates"].values())
    assert result["pilot"]["by_arm"]["search"] == {"missing": 1, "extra": 0}
    assert result["pass"] is False
    # A question outside the pilot's set.
    extra = trace("floor", "c1", 4, "k999", DO, 0.0, model=PILOT_MODEL)
    assert check([*pilot(), extra])["pilot"]["by_arm"]["floor"] == {"missing": 0, "extra": 1}


def test_pilot_questions_are_the_main_set_for_the_first_three_cases() -> None:
    questions = gates.pilot_questions()
    cases = list(dict.fromkeys(case_id for case_id, _, _ in questions))
    assert cases == gates.manifest_case_order()[:3]
    assert {cycle for _, cycle, _ in questions} == {0, 4}
