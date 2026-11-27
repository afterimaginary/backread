"""Seeded case order and the two question sets, written once to a committed manifest.

PLAN.md ("Seeds and question sets") fixes the rules; this module only carries them out:

- **Case order:** the case ids sorted as strings, then shuffled with
  `random.Random(CASE_ORDER_SEED)`. A run sized to *n* cases takes the first *n*.
- **Main set:** every question at cycles 0 and 4.
- **Second-model set:** cycle 4 only; for each family, sorted by name, that case's questions in
  the family sorted by key, and one picked with
  `random.Random(f"{QUESTION_SAMPLING_SEED}:{case_id}:{family}").choice`.

`MANIFEST` holds both sets for all 48 cases, in case order, so every run reads the same list and
a change to it shows up in review. Regenerate it with `scripts/write_question_sets.py`.
"""

import csv
import io
import random
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from backread_exp.dataset import Case, Question

CASE_ORDER_SEED = 20261126
QUESTION_SAMPLING_SEED = 20261127

MAIN_CYCLES = (0, 4)
SECOND_MODEL_CYCLE = 4

MANIFEST = Path(__file__).parents[2] / "data" / "question-sets.csv"

type QuestionSet = Literal["main", "second-model"]

COLUMNS = ("set", "case_rank", "case_id", "cycle", "key", "family")


@dataclass(frozen=True, slots=True)
class Entry:
    """One question of a set: `(case_id, cycle, key)` identifies it."""

    set: QuestionSet
    case_rank: int
    """The case's position in case order, from 0: a run of *n* cases takes ranks below *n*."""
    case_id: str
    cycle: int
    key: str
    family: str


def case_order(case_ids: Iterable[str]) -> list[str]:
    """The case ids in the order runs take them."""
    ordered = sorted(case_ids)
    random.Random(CASE_ORDER_SEED).shuffle(ordered)
    return ordered


def ordered_cases(cases: Iterable[Case]) -> list[Case]:
    """The cases themselves, in case order."""
    by_id = {case.case_id: case for case in cases}
    return [by_id[case_id] for case_id in case_order(by_id)]


def main_set(cases: Sequence[Case]) -> list[Entry]:
    """Every question at cycles 0 and 4, for `cases` already in case order."""
    return [
        _entry("main", rank, case, cycle, question)
        for rank, case in enumerate(cases)
        for cycle in MAIN_CYCLES
        for question in case.cycles[cycle].questions
    ]


def second_model_set(cases: Sequence[Case]) -> list[Entry]:
    """One seeded cycle-4 question per family per case, for `cases` already in case order."""
    entries: list[Entry] = []
    for rank, case in enumerate(cases):
        by_family: dict[str, list[Question]] = {}
        for question in case.cycles[SECOND_MODEL_CYCLE].questions:
            by_family.setdefault(question.family, []).append(question)
        for family in sorted(by_family):
            candidates = sorted(by_family[family], key=lambda question: question.key)
            rng = random.Random(f"{QUESTION_SAMPLING_SEED}:{case.case_id}:{family}")
            entries.append(
                _entry("second-model", rank, case, SECOND_MODEL_CYCLE, rng.choice(candidates))
            )
    return entries


def manifest_text(cases: Iterable[Case]) -> str:
    """The manifest for `cases`: the main set, then the second-model set, both in case order."""
    ordered = ordered_cases(cases)
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(COLUMNS)
    for entry in main_set(ordered) + second_model_set(ordered):
        writer.writerow(
            (entry.set, entry.case_rank, entry.case_id, entry.cycle, entry.key, entry.family)
        )
    return buffer.getvalue()


def read_manifest(path: Path = MANIFEST) -> list[Entry]:
    """Every entry of the committed manifest, in file order."""
    with path.open(newline="") as file:
        reader = csv.DictReader(file)
        if tuple(reader.fieldnames or ()) != COLUMNS:
            raise ValueError(f"{path} has columns {reader.fieldnames}, expected {list(COLUMNS)}")
        return [
            Entry(
                set=_question_set(row["set"]),
                case_rank=int(row["case_rank"]),
                case_id=row["case_id"],
                cycle=int(row["cycle"]),
                key=row["key"],
                family=row["family"],
            )
            for row in reader
        ]


def select(entries: Iterable[Entry], question_set: QuestionSet, n_cases: int) -> list[Entry]:
    """The entries of one set for a run sized to the first `n_cases` cases in case order."""
    return [entry for entry in entries if entry.set == question_set and entry.case_rank < n_cases]


def _entry(
    question_set: QuestionSet, rank: int, case: Case, cycle: int, question: Question
) -> Entry:
    if not question.family:
        raise ValueError(f"{case.case_id} cycle {cycle}: question {question.key!r} has no family")
    return Entry(question_set, rank, case.case_id, cycle, question.key, question.family)


def _question_set(name: str) -> QuestionSet:
    if name == "main" or name == "second-model":
        return name
    raise ValueError(f"unknown question set {name!r}")
