"""Case order and question sets follow PLAN.md exactly, and the manifest is reproducible."""

import random
import re
from pathlib import Path

import pytest
from compactbench.contracts import Probe, ProbeCategory, ProbeFormat
from compactbench.contracts.case import TurnRole

from backread_exp.dataset import Case, Cycle, Turn
from backread_exp.sample import (
    CASE_ORDER_SEED,
    MANIFEST,
    QUESTION_SAMPLING_SEED,
    Entry,
    case_order,
    main_set,
    manifest_text,
    ordered_cases,
    read_manifest,
    second_model_set,
    select,
)

ROOT = Path(__file__).parents[1]
FAMILIES = ("numeric_precision", "decision_override", "entity_confusion")


def question(key: str, family: str) -> Probe:
    return Probe(
        key=key,
        category=ProbeCategory.FACT_RECALL,
        format=ProbeFormat.VALUE,
        question=f"What is {key}?",
        answer=["x"],
        origin_cycle=0,
        family=family,
    )


def make_case(case_id: str, per_family: int = 3) -> Case:
    turn = Turn(id=0, role=TurnRole.USER, content="hello", name=None)
    cycles = tuple(
        Cycle(
            index=index,
            turns=(turn,),
            questions=tuple(
                question(f"{family}/c{index}_{n}", family)
                for n in reversed(range(per_family))  # out of key order on purpose
                for family in FAMILIES
            ),
        )
        for index in range(5)
    )
    return Case(case_id=case_id, seed=0, cycles=cycles)


CASES = tuple(make_case(f"case-{n:02d}") for n in range(10))


def test_seeds_match_plan() -> None:
    plan = (ROOT / "PLAN.md").read_text()
    seeds = dict(re.findall(r"^\| (Case order|Question sampling) \| `(\d+)` \|", plan, re.M))
    assert seeds == {
        "Case order": str(CASE_ORDER_SEED),
        "Question sampling": str(QUESTION_SAMPLING_SEED),
    }


def test_case_order_is_a_seeded_shuffle_of_the_sorted_ids() -> None:
    ids = [case.case_id for case in CASES]
    expected = sorted(ids)
    random.Random(20261126).shuffle(expected)
    assert case_order(reversed(ids)) == expected
    assert [case.case_id for case in ordered_cases(reversed(CASES))] == expected


def test_main_set_is_every_question_at_cycles_0_and_4() -> None:
    entries = main_set(CASES[:2])
    for rank, case in enumerate(CASES[:2]):
        expected = [(0, q.key) for q in case.cycles[0].questions] + [
            (4, q.key) for q in case.cycles[4].questions
        ]
        assert [(e.cycle, e.key) for e in entries if e.case_rank == rank] == expected
    assert {e.set for e in entries} == {"main"}


def test_second_model_set_is_one_question_per_family_per_case() -> None:
    entries = second_model_set(CASES)
    assert len(entries) == len(CASES) * len(FAMILIES)
    for rank, case in enumerate(CASES):
        picked = [e for e in entries if e.case_rank == rank]
        assert [e.family for e in picked] == sorted(FAMILIES)
        assert all(e.case_id == case.case_id and e.cycle == 4 for e in picked)
        cycle_4_keys = {q.key for q in case.cycles[4].questions}
        assert all(e.key in cycle_4_keys and e.key.startswith(f"{e.family}/") for e in picked)


def test_second_model_pick_follows_the_plan_rule() -> None:
    case = CASES[0]
    for entry in second_model_set([case]):
        candidates = sorted(
            (q for q in case.cycles[4].questions if q.family == entry.family),
            key=lambda q: q.key,
        )
        rng = random.Random(f"20261127:{case.case_id}:{entry.family}")
        assert entry.key == rng.choice(candidates).key


def test_second_model_pick_does_not_depend_on_run_size_or_position() -> None:
    alone = second_model_set([CASES[5]])
    among = [e for e in second_model_set(CASES) if e.case_id == CASES[5].case_id]
    assert [(e.key, e.family) for e in alone] == [(e.key, e.family) for e in among]


def test_picks_vary_across_cases() -> None:
    keys = {e.key.split("/")[1].split("_")[1] for e in second_model_set(CASES)}
    assert len(keys) > 1  # not always the same position in the sorted candidates


def test_question_without_family_is_refused() -> None:
    case = make_case("case-x")
    bare = Cycle(index=4, turns=case.cycles[4].turns, questions=(question("k", ""),))
    broken = Case(case_id="case-x", seed=0, cycles=(*case.cycles[:4], bare))
    with pytest.raises(ValueError, match="no family"):
        second_model_set([broken])


def test_manifest_is_byte_identical_across_runs_and_input_order() -> None:
    first = manifest_text(CASES)
    assert manifest_text(reversed(CASES)) == first
    assert first.startswith("set,case_rank,case_id,cycle,key,family\n")
    assert "\r" not in first


def test_manifest_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "question-sets.csv"
    path.write_text(manifest_text(CASES), newline="")
    ordered = ordered_cases(CASES)
    assert read_manifest(path) == main_set(ordered) + second_model_set(ordered)


def test_select_takes_the_first_cases_of_one_set() -> None:
    ordered = ordered_cases(CASES)
    entries = main_set(ordered) + second_model_set(ordered)
    pilot = select(entries, "main", 3)
    assert {e.case_id for e in pilot} == {case.case_id for case in ordered[:3]}
    assert pilot == main_set(ordered[:3])
    assert select(entries, "second-model", 2) == second_model_set(ordered[:2])


def test_read_manifest_refuses_other_columns(tmp_path: Path) -> None:
    path = tmp_path / "bad.csv"
    path.write_text("case_id,cycle,key\n")
    with pytest.raises(ValueError, match="columns"):
        read_manifest(path)


# The committed manifest matches the practice suite.


@pytest.fixture(scope="module")
def entries() -> list[Entry]:
    return read_manifest()


@pytest.mark.integration
def test_regenerates_byte_identically() -> None:
    """Loading the suite needs tiktoken's file, so this runs under `make verify` only."""
    from backread_exp.dataset import load_practice

    assert manifest_text(load_practice()) == MANIFEST.read_text(encoding="utf-8")


def test_sizes(entries: list[Entry]) -> None:
    assert len(select(entries, "main", 48)) == 1802
    assert len(select(entries, "second-model", 48)) == 48 * 8
    assert len({e.case_id for e in entries}) == 48


def test_second_model_set_is_family_balanced(entries: list[Entry]) -> None:
    second = select(entries, "second-model", 48)
    families = sorted({e.family for e in entries})
    assert len(families) == 8
    for rank in range(48):
        assert [e.family for e in second if e.case_rank == rank] == families


def test_questions_are_unique_per_set(entries: list[Entry]) -> None:
    for name in ("main", "second-model"):
        ids = [(e.case_id, e.cycle, e.key) for e in entries if e.set == name]
        assert len(ids) == len(set(ids))
