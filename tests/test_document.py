"""REPORT.md's generated blocks are rewritten from the summary and nothing else is touched; a
block whose run isn't in yet says so; bad markers are refused."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from chart_fixtures import chart_summary

from backread_exp import charts, document
from backread_exp.cost import LedgerEntry
from backread_exp.document import BLOCKS, Sources, rewrite, update
from backread_exp.run import RunError

EVERY_BLOCK = [*BLOCKS, *(f"chart:{stem}" for stem in charts.CHARTS)]


def entry(run_id: str, usd: float, upper_bound: bool = False) -> LedgerEntry:
    return LedgerEntry(
        id=f"{run_id}-{usd}",
        time="2026-11-26T00:00:00+00:00",
        run_id=run_id,
        model="fake",
        input_tokens=1,
        cache_write_tokens=0,
        cache_read_tokens=0,
        output_tokens=1,
        usd=usd,
        upper_bound=upper_bound,
    )


@pytest.fixture(scope="module")
def summary() -> dict[str, Any]:
    return json.loads(json.dumps(chart_summary()))


@pytest.fixture(scope="module")
def chart_dir(summary: dict[str, Any], tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("results") / "charts"
    charts.render(summary, out)
    return out


def sources(summary: dict[str, Any], chart_dir: Path, **changes: Any) -> Sources:
    fields: dict[str, Any] = {
        "summary": summary,
        "charts_dir": chart_dir,
        "gallery": None,
        "ledger": [entry("memories-1024-48-cases", 1.0), entry("main-fake", 2.5)],
        "base": chart_dir.parent.parent,
    }
    return Sources(**(fields | changes))


def doc(*names: str) -> str:
    body = "\n\n".join(
        f"<!-- generated:{n} -->\nOLD CONTENT\n<!-- /generated:{n} -->" for n in names
    )
    return f"# Report\n\nProse before.\n\n{body}\n\nProse after.\n"


def contents(text: str, name: str) -> str:
    match = re.search(
        rf"<!-- generated:{re.escape(name)} -->\n(.*?)<!-- /generated:{re.escape(name)} -->",
        text,
        re.DOTALL,
    )
    assert match, name
    return match[1].strip()


def test_every_block_is_replaced_and_the_prose_kept(
    summary: dict[str, Any], chart_dir: Path
) -> None:
    text = rewrite(doc(*EVERY_BLOCK), sources(summary, chart_dir))
    assert "OLD CONTENT" not in text
    assert text.startswith("# Report\n\nProse before.\n\n<!-- generated:runs -->\n\n")
    assert text.endswith("\n\nProse after.\n")
    for name in EVERY_BLOCK:
        assert contents(text, name), name


def test_rewriting_twice_changes_nothing(summary: dict[str, Any], chart_dir: Path) -> None:
    once = rewrite(doc(*EVERY_BLOCK), sources(summary, chart_dir))
    assert rewrite(once, sources(summary, chart_dir)) == once


def test_blocks_hold_the_summary_numbers(summary: dict[str, Any], chart_dir: Path) -> None:
    text = rewrite(doc("main-results", "hypotheses", "by-state"), sources(summary, chart_dir))
    search = summary["main"]["arms"]["search"]
    assert f"| `search` | {search['questions']} | {search['score']['point']:.3f} |" in text
    flip = summary["flip"]
    note = f"({flip['flipped']} of {flip['questions']})"
    assert note in contents(text, "hypotheses")
    assert note in contents(text, "by-state")


def test_missing_runs_say_so(summary: dict[str, Any], chart_dir: Path, tmp_path: Path) -> None:
    trimmed = {**summary, "flip": None, "second_model": None, "shared_questions": None}
    empty = tmp_path / "charts"
    charts.render(trimmed, empty)
    text = rewrite(
        doc("runs", "flip", "second-model", "by-state", "chart:flip", "chart:second-model"),
        sources(trimmed, empty, base=tmp_path),
    )
    assert "**Second model:** not run yet." in contents(text, "runs")
    assert contents(text, "flip") == "No second `summary` run yet, so no flip rate."
    assert contents(text, "second-model") == "No second-model run yet."
    assert "flip rate is unknown" in contents(text, "by-state")
    assert "needs a second `summary` run" in contents(text, "chart:flip")
    assert "needs a second-model run" in contents(text, "chart:second-model")


def test_charts_are_linked_relative_to_the_document(
    summary: dict[str, Any], chart_dir: Path
) -> None:
    text = rewrite(doc("chart:main"), sources(summary, chart_dir, base=chart_dir.parent))
    assert 'srcset="charts/main-dark.svg"' in text
    assert 'src="charts/main-light.svg"' in text


def test_spend_groups_the_ledger(summary: dict[str, Any], chart_dir: Path) -> None:
    ledger = [
        entry("memories-1024-3-cases", 0.25),
        entry("main-claude-haiku-5-5", 10.0),
        entry("calibration", 0.5),
        entry("cache-check", 0.25, upper_bound=True),
    ]
    text = contents(rewrite(doc("spend"), sources(summary, chart_dir, ledger=ledger)), "spend")
    assert "| Memories (compactor calls) | 1 | $0.25 |" in text
    assert "| Calibration and checks | 2 | $0.75 |" in text
    assert "| **Total** | 4 | **$11.00** |" in text
    assert "1 failed calls are counted at their worst case." in text
    assert "ledger total is $2.50 above its traced reader cost ($7.50)." in text  # $7.50 traced
    below = [entry("main-claude-haiku-5-5", 7.0)]
    text = contents(rewrite(doc("spend"), sources(summary, chart_dir, ledger=below)), "spend")
    assert "ledger total is $0.50 below its traced reader cost ($7.50)." in text
    empty = rewrite(doc("spend"), sources(summary, chart_dir, ledger=[]))
    assert contents(empty, "spend") == "No paid calls recorded yet."


def test_the_gallery_loses_its_own_heading(summary: dict[str, Any], chart_dir: Path) -> None:
    gallery = "## Gallery\n\nIntro.\n\n### Search rescued it\n\nBody.\n"
    text = rewrite(doc("gallery"), sources(summary, chart_dir, gallery=gallery))
    assert contents(text, "gallery") == "Intro.\n\n### Search rescued it\n\nBody."


@pytest.mark.parametrize(
    ("text", "error"),
    [
        (doc("no-such-block"), "no generated block called 'no-such-block'"),
        (doc("chart:no-such-chart"), "no generated block called 'chart:no-such-chart'"),
        ("<!-- generated:runs -->\n", "block 'runs' is never closed"),
        ("<!-- /generated:runs -->\n", "REPORT.md:1: block 'runs' ends but was never started"),
        (
            "<!-- generated:runs -->\n<!-- generated:cost -->\n",
            "REPORT.md:2: block 'cost' starts inside 'runs'",
        ),
        (
            "<!-- generated:runs -->\n<!-- /generated:cost -->\n",
            "block 'cost' ends but was never started",
        ),
        ("Prose.\n<!--generated:runs-->\n", "REPORT.md:2: not a block marker"),
        ("<!-- generated: runs -->\n", "REPORT.md:1: not a block marker"),
        ("<!-- generated:runs -->\r\n<!-- /generated:runs -->\r\n", "not a block marker"),
    ],
)
def test_bad_markers_are_refused(
    summary: dict[str, Any], chart_dir: Path, text: str, error: str
) -> None:
    with pytest.raises(RunError, match=re.escape(error)):
        rewrite(text, sources(summary, chart_dir))


def test_update_writes_only_on_a_change(
    summary: dict[str, Any], chart_dir: Path, tmp_path: Path
) -> None:
    path = tmp_path / "REPORT.md"
    path.write_text(doc("cycles"))
    assert update(path, sources(summary, chart_dir)) == [path]
    assert update(path, sources(summary, chart_dir)) == []
    with pytest.raises(RunError, match=r"no .*missing\.md to rewrite"):
        update(tmp_path / "missing.md", sources(summary, chart_dir))


def test_the_committed_report_names_only_known_blocks() -> None:
    text = (Path(__file__).parent.parent / "REPORT.md").read_text()
    names = re.findall(r"<!-- generated:(\S+) -->", text)
    assert names
    for name in names:
        document.block_for(name)


def test_third_model_block(summary: dict[str, Any], chart_dir: Path) -> None:
    assert contents(rewrite(doc("third-model"), sources(summary, chart_dir)), "third-model") == (
        "No third-model run yet."
    )
    third = {**summary["second_model"], "model": "opus"}
    shared = {
        arm: {**s, "third_model": s["second_model"]}
        for arm, s in summary["shared_questions"].items()
    }
    full = {**summary, "third_model": third, "shared_all": shared}
    text = rewrite(doc("runs", "third-model"), sources(full, chart_dir))
    assert "**Third model (an extra, added after the plan):**" in contents(text, "runs")
    assert "On the questions all three models answered:" in contents(text, "third-model")
    assert "Score, `opus`" in contents(text, "third-model")
