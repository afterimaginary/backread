"""The README's numbers match the committed summary and ledger; a number that moves is caught."""

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from backread_exp import gallery, readme
from backread_exp.cost import Ledger, LedgerEntry
from backread_exp.report import LEDGER

ROOT = Path(__file__).parents[1]
PICKS = len(gallery.read_picks(ROOT / "results" / gallery.PICKS))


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
    assert readme.problems(text, summary, ledger, PICKS) == []


def test_a_moved_score_is_caught(
    text: str, summary: dict[str, Any], ledger: list[LedgerEntry]
) -> None:
    moved = copy.deepcopy(summary)
    moved["main"]["arms"]["search"]["score"]["point"] = 0.79
    found = readme.problems(text, moved, ledger, PICKS)
    assert any("plus search, it scored 0.79" in p for p in found)
    assert any("search 0.79, search-nudged" in p for p in found)


def test_a_moved_hypothesis_number_is_caught(
    text: str, summary: dict[str, Any], ledger: list[LedgerEntry]
) -> None:
    moved = copy.deepcopy(summary)
    h2 = next(h for h in moved["hypotheses"] if h["hypothesis"] == 2)
    h2["search_rate"]["misled"] = 0.5
    h3 = next(h for h in moved["hypotheses"] if h["hypothesis"] == 3)
    h3["verdict"] = "pass"
    found = readme.problems(text, moved, ledger, PICKS)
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
    found = readme.problems(text, summary, [*ledger, extra], PICKS)
    assert any("for the whole project" in p for p in found)
    assert any("| Calibration and checks |" in p for p in found)
    assert not any("Summaries (" in p for p in found)


def test_a_comparison_that_no_longer_holds_is_caught(
    text: str, summary: dict[str, Any], ledger: list[LedgerEntry]
) -> None:
    moved = copy.deepcopy(summary)
    moved["main"]["arms"]["search"]["tokens_per_question"] = 7000.0
    found = readme.problems(text, moved, ledger, PICKS)
    assert found == [
        "says 'used fewer tokens per question than the bigger summary', which the analysis no"
        " longer bears out",
        "says 'Only on Haiku was search cheaper on every measure.', which the analysis no longer"
        " bears out",
    ]


def test_no_second_model_drops_its_fragments(
    summary: dict[str, Any], ledger: list[LedgerEntry]
) -> None:
    alone = {**summary, "second_model": None}
    assert not any("second-model run" in f for f in readme.expected(alone, ledger, PICKS))


def test_a_reworded_comparison_is_caught(
    text: str, summary: dict[str, Any], ledger: list[LedgerEntry]
) -> None:
    reworded = text.replace("`floor` scores zero", "`floor` gets nothing right")
    found = readme.problems(reworded, summary, ledger, PICKS)
    assert found == ["expected, word for word: `floor` scores zero"]


def test_a_changed_gallery_is_caught(
    text: str, summary: dict[str, Any], ledger: list[LedgerEntry]
) -> None:
    found = readme.problems(text, summary, ledger, PICKS + 1)
    assert found == ["expected, word for word: The [gallery](REPORT.md#gallery) has five more"]


def test_a_lost_second_model_is_caught(
    text: str, summary: dict[str, Any], ledger: list[LedgerEntry]
) -> None:
    found = readme.problems(text, {**summary, "second_model": None}, ledger, PICKS)
    assert found == [
        "says 'it was ahead at that point on all three models tried', which the analysis no"
        " longer bears out",
        "says 'Only on Haiku was search cheaper on every measure.', which the analysis no"
        " longer bears out",
        "says 'but less per correct answer', which the analysis no longer bears out",
        "mentions a second-model run, but the summary has no second model",
    ]


def cycle_gap(summary: dict[str, Any], run: str, cycle: int) -> dict[str, Any]:
    return next(
        e["score"]
        for e in summary[run]["cycle_differences"]
        if (e["cycle"], e["a"], e["b"]) == (cycle, "search", "summary-big")
    )


def test_a_moved_cycle_difference_is_caught(
    text: str, summary: dict[str, Any], ledger: list[LedgerEntry]
) -> None:
    moved = copy.deepcopy(summary)
    cycle_gap(moved, "third_model", 4)["low"] = 0.1
    found = readme.problems(text, moved, ledger, PICKS)
    assert any("+0.233 [+0.100, +0.286] on `claude-opus-5-5`" in p for p in found)


def test_a_cycle_0_gap_clear_of_zero_is_not_a_tie(
    text: str, summary: dict[str, Any], ledger: list[LedgerEntry]
) -> None:
    moved = copy.deepcopy(summary)
    cycle_gap(moved, "main", 0)["low"] = 0.001
    found = readme.problems(text, moved, ledger, PICKS)
    assert "says 'After one, they tied', which the analysis no longer bears out" in found


def test_a_cycle_4_gap_touching_zero_is_not_a_lead_on_every_model(
    text: str, summary: dict[str, Any], ledger: list[LedgerEntry]
) -> None:
    moved = copy.deepcopy(summary)
    cycle_gap(moved, "second_model", 4)["low"] = -0.01
    found = readme.problems(text, moved, ledger, PICKS)
    assert (
        "says 'it was ahead at that point on all three models tried', which the analysis no"
        " longer bears out"
    ) in found


def test_search_cheaper_per_question_on_sonnet_breaks_haiku_only(
    text: str, summary: dict[str, Any], ledger: list[LedgerEntry]
) -> None:
    moved = copy.deepcopy(summary)
    moved["second_model"]["arms"]["search"]["usd_per_question"] = 0.01
    found = readme.problems(text, moved, ledger, PICKS)
    assert (
        "says 'Only on Haiku was search cheaper on every measure.', which the analysis no longer"
        " bears out"
    ) in found


def test_a_moved_third_model_score_is_caught(
    text: str, summary: dict[str, Any], ledger: list[LedgerEntry]
) -> None:
    moved = copy.deepcopy(summary)
    moved["shared_all"]["search"]["third_model"]["score"] = 0.70
    found = readme.problems(text, moved, ledger, PICKS)
    assert any("with search, 0.72 and 0.70." in p for p in found)


def test_a_moved_lead_chart_score_is_caught(
    text: str, summary: dict[str, Any], ledger: list[LedgerEntry]
) -> None:
    moved = copy.deepcopy(summary)
    moved["shared_all"]["search"]["second_model"]["score"] = 0.70
    found = readme.problems(text, moved, ledger, PICKS)
    assert any("search 0.72, 0.70, 0.85" in p for p in found)
