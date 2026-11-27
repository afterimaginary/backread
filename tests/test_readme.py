"""The README's numbers match the committed summary and ledger; a number that moves is caught."""

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from backread_exp import readme
from backread_exp.cost import Ledger, LedgerEntry
from backread_exp.report import LEDGER

ROOT = Path(__file__).parents[1]


@pytest.fixture(scope="module")
def summary() -> dict[str, Any]:
    return json.loads((ROOT / "results" / "summary.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def ledger() -> list[LedgerEntry]:
    return Ledger(LEDGER).entries()


@pytest.fixture(scope="module")
def text() -> str:
    return (ROOT / "README.md").read_text(encoding="utf-8")


def test_the_committed_readme_matches(
    text: str, summary: dict[str, Any], ledger: list[LedgerEntry]
) -> None:
    assert readme.problems(text, summary, ledger) == []


def test_a_moved_score_is_caught(
    text: str, summary: dict[str, Any], ledger: list[LedgerEntry]
) -> None:
    moved = copy.deepcopy(summary)
    moved["main"]["arms"]["search"]["score"]["point"] = 0.79
    found = readme.problems(text, moved, ledger)
    assert any("plus search scored 0.79" in p for p in found)
    assert any("search 0.79, search-nudged" in p for p in found)


def test_a_moved_hypothesis_number_is_caught(
    text: str, summary: dict[str, Any], ledger: list[LedgerEntry]
) -> None:
    moved = copy.deepcopy(summary)
    h2 = next(h for h in moved["hypotheses"] if h["hypothesis"] == 2)
    h2["search_rate"]["misled"] = 0.5
    h3 = next(h for h in moved["hypotheses"] if h["hypothesis"] == 3)
    h3["verdict"] = "pass"
    found = readme.problems(text, moved, ledger)
    assert any("it searched on 50.0%" in p for p in found)
    assert any("| **pass** | It cost more" in p for p in found)
    assert any("Four hypotheses were fixed" in p and "Four passed." in p for p in found)


def test_new_spend_is_caught(text: str, summary: dict[str, Any], ledger: list[LedgerEntry]) -> None:
    extra = LedgerEntry(
        id="extra",
        time="2026-11-27T00:00:00+00:00",
        run_id="check-extra",
        model="fake",
        input_tokens=1,
        cache_write_tokens=0,
        cache_read_tokens=0,
        output_tokens=1,
        usd=1.0,
    )
    found = readme.problems(text, summary, [*ledger, extra])
    assert any("for the whole project" in p for p in found)
    assert any("| Calibration and checks |" in p for p in found)
    assert not any("Summaries (" in p for p in found)


def test_a_comparison_that_no_longer_holds_is_caught(
    text: str, summary: dict[str, Any], ledger: list[LedgerEntry]
) -> None:
    moved = copy.deepcopy(summary)
    moved["main"]["arms"]["search"]["tokens_per_question"] = 7000.0
    found = readme.problems(text, moved, ledger)
    assert found == [
        "says `search` used fewer tokens per question than `summary-big`, which no longer holds"
    ]


def test_no_second_model_drops_its_fragments(
    summary: dict[str, Any], ledger: list[LedgerEntry]
) -> None:
    alone = {**summary, "second_model": None}
    assert not any("second-model run" in f for f in readme.expected(alone, ledger))
