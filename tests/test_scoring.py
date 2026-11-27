"""The scoring wrapper: every answer format, every value kind, and each way an answer can go."""

import re
import tomllib
from pathlib import Path

import pytest

from backread_exp.scoring import (
    COMPACTBENCH_VERSION,
    NOT_STATED,
    Probe,
    ProbeCategory,
    ProbeFormat,
    ProbeResult,
    ValueKind,
    counted,
    score,
)

PYPROJECT = Path(__file__).parents[1] / "pyproject.toml"


def probe(
    fmt: ProbeFormat,
    answer: list[str],
    *,
    options: list[str] | None = None,
    kind: ValueKind = ValueKind.TEXT,
    stale: list[str] | None = None,
    traps: list[str] | None = None,
) -> Probe:
    return Probe(
        key="q",
        category=ProbeCategory.FACT_RECALL,
        format=fmt,
        question="Which one?",
        options=options or [],
        answer=answer,
        value_kind=kind,
        stale=stale or [],
        traps=traps or [],
        origin_cycle=0,
    )


# Options A-E: right, stale, trap, plain wrong, not stated.
SINGLE = probe(
    ProbeFormat.SINGLE,
    ["Postgres"],
    options=["Postgres", "MySQL", "SQLite", "Redis", NOT_STATED],
    stale=["MySQL"],
    traps=["SQLite"],
)
SINGLE_ABSTAIN = probe(
    ProbeFormat.SINGLE, [NOT_STATED], options=["Postgres", "MySQL", "SQLite", NOT_STATED]
)

# Options A-E: right, right, stale, trap, plain wrong.
MULTI = probe(
    ProbeFormat.MULTI,
    ["Alice", "Bob"],
    options=["Alice", "Bob", "Carol", "Dan", "Eve"],
    stale=["Carol"],
    traps=["Dan"],
)
MULTI_ABSTAIN = probe(ProbeFormat.MULTI, [], options=["Alice", "Bob", "Carol"])

VALUE = probe(ProbeFormat.VALUE, ["14"], kind=ValueKind.NUMBER, stale=["12"], traps=["20"])
VALUE_ABSTAIN = probe(ProbeFormat.VALUE, [NOT_STATED], kind=ValueKind.NUMBER)

LIST = probe(
    ProbeFormat.LIST, ["Alice", "Bob"], kind=ValueKind.NAME, stale=["Carol"], traps=["Dan"]
)
LIST_ABSTAIN = probe(ProbeFormat.LIST, [], kind=ValueKind.NAME)


def outcome(result: ProbeResult) -> tuple[float, bool, bool, bool, bool]:
    return (result.score, result.answered, result.stale, result.trapped, result.abstained)


#          score answered stale  trapped abstained
RIGHT = (1.0, True, False, False, False)
WRONG = (0.0, True, False, False, False)
STALE = (0.0, True, True, False, False)
TRAP = (0.0, True, False, True, False)
ABSTAIN_RIGHT = (1.0, True, False, False, True)
ABSTAIN_WRONG = (0.0, True, False, False, True)
UNPARSABLE = (0.0, False, False, False, False)

CASES: list[tuple[str, Probe, object, tuple[float, bool, bool, bool, bool]]] = [
    # single: one option letter or the option's text.
    ("single right by letter", SINGLE, "A", RIGHT),
    ("single right by text", SINGLE, "postgres", RIGHT),
    ("single right with punctuation", SINGLE, "(A)", RIGHT),
    ("single wrong", SINGLE, "D", WRONG),
    ("single two picks", SINGLE, ["A", "D"], WRONG),
    ("single stale", SINGLE, "B", STALE),
    ("single trap", SINGLE, "C", TRAP),
    ("single abstains when an answer exists", SINGLE, "E", ABSTAIN_WRONG),
    ("single abstains rightly", SINGLE_ABSTAIN, "D", ABSTAIN_RIGHT),
    ("single answers when nothing was settled", SINGLE_ABSTAIN, "A", WRONG),
    ("single abstains by option text", SINGLE_ABSTAIN, NOT_STATED, ABSTAIN_RIGHT),
    ("single abstains with the value token", SINGLE_ABSTAIN, "NOT_STATED", UNPARSABLE),
    ("single abstains in words", SINGLE_ABSTAIN, "unknown", UNPARSABLE),
    ("single letter out of range", SINGLE, "Z", UNPARSABLE),
    ("single no answer", SINGLE, None, UNPARSABLE),
    ("single object", SINGLE, {"answer": "A"}, UNPARSABLE),
    # multi: select all that apply, (right - wrong) / right answers, floored at 0.
    ("multi right", MULTI, ["A", "B"], RIGHT),
    ("multi right in one string", MULTI, "B, A", RIGHT),
    ("multi half right", MULTI, ["A"], (0.5, True, False, False, False)),
    ("multi wrong", MULTI, ["E"], WRONG),
    ("multi select everything", MULTI, ["A", "B", "C", "D", "E"], (0.0, True, True, True, False)),
    ("multi stale", MULTI, ["A", "B", "C"], (0.5, True, True, False, False)),
    ("multi trap", MULTI, ["A", "B", "D"], (0.5, True, False, True, False)),
    ("multi abstains when answers exist", MULTI, [], WRONG),
    ("multi abstains rightly", MULTI_ABSTAIN, [], RIGHT),
    ("multi answers when nothing applies", MULTI_ABSTAIN, ["A"], WRONG),
    ("multi abstains with the value token", MULTI_ABSTAIN, ["NOT_STATED"], UNPARSABLE),
    ("multi unknown letter", MULTI, ["A", "Z"], UNPARSABLE),
    ("multi no answer", MULTI, None, UNPARSABLE),
    # value: one exact value, normalized by its kind.
    ("value right", VALUE, "14", RIGHT),
    ("value right as a number", VALUE, 14, RIGHT),
    ("value wrong", VALUE, "15", WRONG),
    ("value stale", VALUE, "12", STALE),
    ("value trap", VALUE, "20.0", TRAP),
    ("value abstains when an answer exists", VALUE, "NOT_STATED", ABSTAIN_WRONG),
    ("value abstains rightly", VALUE_ABSTAIN, "NOT_STATED", ABSTAIN_RIGHT),
    ("value abstains rightly in words", VALUE_ABSTAIN, "Not stated.", ABSTAIN_RIGHT),
    ("value answers when nothing was settled", VALUE_ABSTAIN, "14", WRONG),
    ("value two values", VALUE, ["14", "15"], WRONG),
    ("value empty list", VALUE, [], UNPARSABLE),
    ("value no answer", VALUE, None, UNPARSABLE),
    ("value list of objects", VALUE, [{"v": 14}], UNPARSABLE),
    ("value boolean", VALUE, True, UNPARSABLE),
    # list: every value in a set, scored like multi.
    ("list right", LIST, ["bob", "Alice"], RIGHT),
    ("list right in one string", LIST, "Alice; Bob", RIGHT),
    ("list half right", LIST, ["Alice"], (0.5, True, False, False, False)),
    ("list wrong", LIST, ["Eve"], WRONG),
    ("list stale", LIST, ["Alice", "Bob", "Carol"], (0.5, True, True, False, False)),
    ("list trap", LIST, ["Alice", "Bob", "Dan"], (0.5, True, False, True, False)),
    ("list abstains when answers exist", LIST, ["NOT_STATED"], ABSTAIN_WRONG),
    ("list abstains rightly", LIST_ABSTAIN, ["NOT_STATED"], ABSTAIN_RIGHT),
    ("list answers when nothing was settled", LIST_ABSTAIN, ["Alice"], WRONG),
    ("list no answer", LIST, None, UNPARSABLE),
    ("list of objects", LIST, [None], UNPARSABLE),
]


@pytest.mark.parametrize(
    ("case_probe", "raw", "expected"),
    [pytest.param(p, raw, want, id=name) for name, p, raw, want in CASES],
)
def test_score(
    case_probe: Probe, raw: object, expected: tuple[float, bool, bool, bool, bool]
) -> None:
    assert outcome(score(case_probe, raw)) == expected


def test_every_format_is_covered() -> None:
    assert {p.format for _, p, _, _ in CASES} == set(ProbeFormat)


# Per value kind: the right answer as written, the same value in another surface form, and a
# wrong value that differs only in what the kind's normalization keeps.
VALUE_KINDS: list[tuple[ValueKind, str, str, str]] = [
    (ValueKind.TEXT, "the staging cluster", "Staging  cluster.", "production cluster"),
    (ValueKind.NUMBER, "1500", "1,500", "150"),
    (ValueKind.NUMBER, "1500", "1.5k", "1.5"),
    (ValueKind.MONEY, "$2,400", "2400 USD", "$2,500"),
    (ValueKind.DATE, "2026-03-14", "March 14th, 2026", "2026-03-15"),
    (ValueKind.IDENT, "INC-4471", "inc 4471", "INC-4417"),
    (ValueKind.VERSION, "v2.3.1", "version 2.3.1", "2.3.10"),
    (ValueKind.NAME, "Priya Raman", "priya  raman", "Priya Rahman"),
]


@pytest.mark.parametrize(("kind", "answer", "same", "different"), VALUE_KINDS)
def test_value_kind_normalization(kind: ValueKind, answer: str, same: str, different: str) -> None:
    question = probe(ProbeFormat.VALUE, [answer], kind=kind)
    assert score(question, answer).score == 1.0
    assert score(question, same).score == 1.0
    assert score(question, different).score == 0.0


@pytest.mark.parametrize(("kind", "answer", "same", "different"), VALUE_KINDS)
def test_list_uses_value_kind(kind: ValueKind, answer: str, same: str, different: str) -> None:
    # Two values per answer, because a one-item list is split on commas (see below).
    question = probe(ProbeFormat.LIST, [answer, "other"], kind=kind)
    assert score(question, [same, "other"]).score == 1.0
    assert score(question, [different, "other"]).score == 0.0


def test_one_item_list_is_split_on_commas() -> None:
    # CompactBench reads a one-item list as a comma-separated string, so a single value that
    # contains a comma is scored as several values. Kept as is: scores stay CompactBench's.
    question = probe(ProbeFormat.LIST, ["1500"], kind=ValueKind.NUMBER)
    assert score(question, ["1500"]).score == 1.0
    assert score(question, ["1,500"]).score == 0.0


def test_every_value_kind_is_covered() -> None:
    assert {kind for kind, _, _, _ in VALUE_KINDS} == set(ValueKind)


def test_counted_leaves_out_abstention_answered_right() -> None:
    results = [
        score(SINGLE, "A"),  # right: counts 1
        score(SINGLE, "D"),  # wrong: counts 0
        score(SINGLE_ABSTAIN, "D"),  # abstention right: left out
        score(SINGLE_ABSTAIN, "A"),  # abstention wrong: counts 0
        score(MULTI, ["A"]),  # partial: counts 0.5
        score(VALUE, None),  # unparsable: counts 0
    ]
    assert counted(results) == [1.0, 0.0, 0.0, 0.5, 0.0]


def test_counted_skips_control_arms_that_did_not_run() -> None:
    assert counted([score(SINGLE, "A")], arm="oracle_score") == []


def test_pin_matches_pyproject() -> None:
    groups = tomllib.loads(PYPROJECT.read_text())["dependency-groups"]
    pins = [
        m.group(1)
        for spec in groups["experiment"]
        if (m := re.fullmatch(r"compactbench==(\S+)", spec)) is not None
    ]
    assert pins == [COMPACTBENCH_VERSION]
