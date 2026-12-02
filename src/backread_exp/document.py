"""REPORT.md's generated blocks: every number, table and chart link in the report, rewritten
from the analysis by `make report`.

A block is a named pair of HTML comments, which GitHub doesn't show:

    <!-- generated:main-results -->
    (rewritten on every report)
    <!-- /generated:main-results -->

Everything outside the markers is prose and is left alone; everything inside is replaced. Prose
cites numbers by pointing at a block rather than restating them, so no number in the report can
go stale. The blocks (`BLOCKS`, plus `chart:<name>` for each chart):

- `runs`: the runs the report reads: models, cases, questions per arm.
- `hypotheses`: each hypothesis's verdict and conditions, with the flip rate.
- `main-results`: the main run's score per arm with 95% intervals, usable share, stale-answer
  and trap rates.
- `differences`: paired differences between arms, with intervals.
- `summary-states`: how many questions are in each summary state.
- `by-state`: recovery and search rate by summary state, with the flip rate.
- `cycles`, `families`: score by cycle and by family.
- `cycle-differences`: `search`'s paired score differences from each summary at each cycle, for
  every model. Added after the plan (PLAN.md, Deviations).
- `answered`: the main run's wrong and stale answers among answers that commit to a value, and
  the nudge's paired difference in both. Added after the plan (PLAN.md, Deviations).
- `flip`: the flip rate between the two `summary` runs, overall and by family.
- `cost`: the main run's reader cost per arm, and whether `search` or `summary-big` paid less
  per correct answer.
- `spend`: every paid call in the project ledger, by part of the experiment, and how far the
  main run's ledger total is above its traced cost.
- `second-model`: the second-model run, and both models on their shared questions.
- `third-model`: the third-model run, an extra added after the plan, and all three models on
  their shared questions.
- `gallery`: the trace gallery, from `results/gallery-picks.json`.
- `chart:<name>`: one chart from `results/charts/` (see `backread_exp.charts`), light or dark to
  match the reader's theme.

A block whose run isn't in yet says so in one line, so the same REPORT.md works before and after
every run. An unknown block name or an unclosed marker is refused. Nothing here reads traces or
touches the network.
"""

import os
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backread_exp import analyze, charts
from backread_exp.analyze import FAMILIES, SEARCH_ARMS
from backread_exp.cost import LedgerEntry
from backread_exp.run import RunError


@dataclass(frozen=True)
class Sources:
    """What the blocks are made from."""

    summary: dict[str, Any]
    """The analysis, as `analyze.summarize` returns it."""
    charts_dir: Path
    """Where the charts were drawn."""
    gallery: str | None
    """The gallery's Markdown with links relative to the document, or None without picks."""
    ledger: Sequence[LedgerEntry]
    """Every paid call in the project."""
    base: Path
    """The document's directory: links are relative to it."""


Block = Callable[[Sources], list[str]]

_MARKER = re.compile(r"^<!-- (?P<end>/?)generated:(?P<name>\S+) -->[ \t]*$", re.MULTILINE)
_NEAR_MISS = re.compile(r"<!--\s*/?\s*generated\s*:", re.IGNORECASE)
"""Anything that looks like a marker: one that isn't exactly `_MARKER` is refused, not taken
for prose."""


def _link(path: Path, base: Path) -> str:
    return Path(os.path.relpath(path, base)).as_posix()


# --- Blocks ----------------------------------------------------------------------------------


def _runs(sources: Sources) -> list[str]:
    summary = sources.summary
    main = summary["main"]
    per_arm = sorted({a["questions"] for a in main["arms"].values()})
    lines = [
        f"- **Main run:** {analyze.run_line(main)[:-1]}; arms "
        + ", ".join(f"`{arm}`" for arm in main["arms"])
        + f"; {' or '.join(f'{n:,}' for n in per_arm)} questions per arm, "
        f"{main['questions']:,} in all.",
    ]
    flip = summary["flip"]
    lines.append(
        "- **Second `summary` run:** the `summary` arm asked again;"
        f" {flip['questions']:,} questions have a summary state in both runs."
        if flip is not None
        else "- **Second `summary` run:** not run yet."
    )
    second = summary["second_model"]
    if second is None:
        lines.append("- **Second model:** not run yet.")
    else:
        per_arm = sorted({a["questions"] for a in second["arms"].values()})
        lines.append(
            f"- **Second model:** {analyze.run_line(second)[:-1]}; arms "
            + ", ".join(f"`{arm}`" for arm in second["arms"])
            + f"; {' or '.join(f'{n:,}' for n in per_arm)} questions per arm."
        )
    third = summary.get("third_model")
    if third is not None:
        per_arm = sorted({a["questions"] for a in third["arms"].values()})
        lines.append(
            f"- **Third model (an extra, added after the plan):** {analyze.run_line(third)[:-1]};"
            " arms "
            + ", ".join(f"`{arm}`" for arm in third["arms"])
            + f"; {' or '.join(f'{n:,}' for n in per_arm)} questions per arm."
        )
    return lines


def _hypotheses(sources: Sources) -> list[str]:
    note = analyze.flip_note(sources.summary["flip"])
    return [
        *analyze.hypotheses_table(sources.summary),
        "",
        f"Hypothesis 2 depends on summary state. {note}",
    ]


def _main_results(sources: Sources) -> list[str]:
    main = sources.summary["main"]
    return [analyze.run_line(main), "", *analyze.arms_table(main)]


def _differences(sources: Sources) -> list[str]:
    return analyze.differences_table(sources.summary["main"])


def _summary_states(sources: Sources) -> list[str]:
    return [*analyze.states_table(sources.summary), "", analyze.flip_note(sources.summary["flip"])]


def _by_state(sources: Sources) -> list[str]:
    note = analyze.flip_note(sources.summary["flip"])
    return [*analyze.by_state_table(sources.summary["main"]), "", note]


def _cycles(sources: Sources) -> list[str]:
    return analyze.cycles_table(sources.summary["main"])


def _cycle_differences(sources: Sources) -> list[str]:
    summary = sources.summary
    runs = [summary["main"], summary["second_model"], summary.get("third_model")]
    return analyze.cycle_differences_table([run for run in runs if run is not None])


def _answered(sources: Sources) -> list[str]:
    main = sources.summary["main"]
    lines = analyze.answered_table(main)
    pair = next(
        (d for d in main["differences"] if (d["a"], d["b"]) == ("search-nudged", "search")), None
    )
    if pair is not None:
        wrong, stale = pair["wrong_among_answered"], pair["stale_among_answered"]
        lines += [
            "",
            "`search-nudged` - `search`, paired by case, in percentage points: wrong among"
            f" answered {_points(wrong['point'])} {analyze.fmt_interval(wrong, _points)}, stale"
            f" among answered {_points(stale['point'])} {analyze.fmt_interval(stale, _points)}.",
        ]
    return lines


def _points(value: float | None) -> str:
    """A difference of two rates, in percentage points with its sign."""
    return "n/a" if value is None else f"{100 * value:+.1f}"


def _families(sources: Sources) -> list[str]:
    return analyze.families_table(sources.summary["main"])


def _flip(sources: Sources) -> list[str]:
    flip = sources.summary["flip"]
    if flip is None:
        return ["No second `summary` run yet, so no flip rate."]
    rows = [
        [family, f"{analyze.fmt_pct(f['rate'])} ({f['flipped']} of {f['questions']})"]
        for family in FAMILIES
        for f in [flip["by_family"][family]]
    ]
    rows.append(
        [
            "**all families**",
            f"{analyze.fmt_pct(flip['rate'])} ({flip['flipped']} of {flip['questions']})",
        ]
    )
    return analyze.md_table(["Family", "Flip rate"], rows)


def _per_thousand(usd: float | None) -> str:
    return "n/a" if usd is None else f"${1000 * usd:.2f}"


def _cost(sources: Sources) -> list[str]:
    summary = sources.summary
    arms: dict[str, Any] = summary["main"]["arms"]
    lines = analyze.md_table(
        ["Arm", "Questions", "Correct", "Tokens / question", "Dollars", "$ / 1,000 correct"],
        [
            [
                f"`{arm}`",
                f"{a['questions']:,}",
                f"{a['correct']:,}",
                f"{a['tokens_per_question']:,.0f}",
                f"${a['usd_total']:.2f}",
                _per_thousand(a["usd_per_correct"]),
            ]
            for arm, a in arms.items()
        ],
    )
    lines += ["", f"Reader requests only; {_total(arms)} for the main run."]
    h4 = next((h for h in summary["hypotheses"] if h["hypothesis"] == 4), None)
    if h4 is not None:
        per = h4["usd_per_correct"]
        cheaper = h4["cheaper_per_correct"]
        lines.append(
            f"Per 1,000 correct answers `search` cost {_per_thousand(per['search'])} and"
            f" `summary-big` {_per_thousand(per['summary-big'])}: "
            + (f"`{cheaper}` was cheaper." if cheaper else "neither was cheaper.")
        )
    return lines


def _total(arms: dict[str, Any]) -> str:
    return f"${sum(a['usd_total'] for a in arms.values()):.2f}"


MAIN_SPEND = "Main run (pilot included)"

SPEND_PARTS = (
    ("memories-", "Memories (compactor calls)"),
    ("main-", MAIN_SPEND),
    ("summary-rerun-", "Second `summary` run"),
    ("second-model-", "Second model"),
    ("third-model-", "Third model"),
)
"""Ledger run id prefixes, in report order. Anything else is calibration or a check."""


OTHER_SPEND = "Calibration and checks"


def spend_parts(ledger: Sequence[LedgerEntry]) -> dict[str, list[LedgerEntry]]:
    """The ledger's entries by part of the experiment, in report order, `OTHER_SPEND` last."""
    parts: dict[str, list[LedgerEntry]] = {label: [] for _, label in SPEND_PARTS}
    parts[OTHER_SPEND] = []
    for entry in ledger:
        label = next(
            (lab for prefix, lab in SPEND_PARTS if entry.run_id.startswith(prefix)), OTHER_SPEND
        )
        parts[label].append(entry)
    return parts


def _spend(sources: Sources) -> list[str]:
    if not sources.ledger:
        return ["No paid calls recorded yet."]
    parts = spend_parts(sources.ledger)
    rows = [
        [label, f"{len(entries):,}", f"${sum(e.usd for e in entries):.2f}"]
        for label, entries in parts.items()
        if entries
    ]
    total = sum(e.usd for e in sources.ledger)
    rows.append(["**Total**", f"{len(sources.ledger):,}", f"**${total:.2f}**"])
    lines = analyze.md_table(["Part", "Paid calls", "Dollars"], rows)
    lines += [
        "",
        "The ledger counts every paid call; the cost table counts only the requests saved in"
        " each run's traces.",
    ]
    if main := parts[MAIN_SPEND]:
        gap = sum(e.usd for e in main) - sum(
            a["usd_total"] for a in sources.summary["main"]["arms"].values()
        )
        side = "above" if gap >= 0 else "below"
        lines.append(
            f"The main run's ledger total is ${abs(gap):.2f} {side} its traced reader cost"
            f" ({_total(sources.summary['main']['arms'])})."
        )
    bounded = sum(e.upper_bound for e in sources.ledger)
    if bounded:
        lines += ["", f"{bounded} failed calls are counted at their worst case."]
    return lines


def _second_model(sources: Sources) -> list[str]:
    summary = sources.summary
    second = summary["second_model"]
    if second is None:
        return ["No second-model run yet."]
    lines = [analyze.run_line(second), "", *analyze.arms_table(second)]
    shared: dict[str, Any] = summary["shared_questions"] or {}
    main_model, second_model = summary["main"]["model"], second["model"]
    lines += ["", "On the questions both models answered:", ""]
    lines += analyze.md_table(
        [
            "Arm",
            "Questions",
            f"Score, `{main_model}`",
            f"Score, `{second_model}`",
            f"Search rate, `{main_model}`",
            f"Search rate, `{second_model}`",
        ],
        [
            [
                f"`{arm}`",
                f"{s['questions']:,}",
                analyze.fmt_num(s["main"]["score"]),
                analyze.fmt_num(s["second_model"]["score"]),
                analyze.fmt_pct(s["main"]["search_rate"]) if arm in SEARCH_ARMS else "",
                analyze.fmt_pct(s["second_model"]["search_rate"]) if arm in SEARCH_ARMS else "",
            ]
            for arm, s in shared.items()
        ],
    )
    return lines


def _third_model(sources: Sources) -> list[str]:
    summary = sources.summary
    third = summary.get("third_model")
    if third is None:
        return ["No third-model run yet."]
    lines = [analyze.run_line(third), "", *analyze.arms_table(third)]
    shared: dict[str, Any] = summary.get("shared_all") or {}
    models = [summary["main"]["model"], summary["second_model"]["model"], third["model"]]
    lines += ["", "On the questions all three models answered:", ""]
    lines += analyze.md_table(
        [
            "Arm",
            "Questions",
            *[f"Score, `{m}`" for m in models],
            *[f"Search rate, `{m}`" for m in models],
        ],
        [
            [
                f"`{arm}`",
                f"{s['questions']:,}",
                *[analyze.fmt_num(s[side]["score"]) for side in SIDES],
                *[
                    analyze.fmt_pct(s[side]["search_rate"]) if arm in SEARCH_ARMS else ""
                    for side in SIDES
                ],
            ]
            for arm, s in shared.items()
        ],
    )
    return lines


SIDES = ("main", "second_model", "third_model")


def _gallery(sources: Sources) -> list[str]:
    if sources.gallery is None:
        return ["No traces picked yet (`results/gallery-picks.json`)."]
    lines = sources.gallery.rstrip("\n").splitlines()
    if lines and lines[0].startswith("## "):  # the report's own heading names the section
        lines = lines[1:]
    while lines and not lines[0]:
        lines = lines[1:]
    return lines


BLOCKS: dict[str, Block] = {
    "runs": _runs,
    "hypotheses": _hypotheses,
    "main-results": _main_results,
    "differences": _differences,
    "summary-states": _summary_states,
    "by-state": _by_state,
    "cycles": _cycles,
    "cycle-differences": _cycle_differences,
    "answered": _answered,
    "families": _families,
    "flip": _flip,
    "cost": _cost,
    "spend": _spend,
    "second-model": _second_model,
    "third-model": _third_model,
    "gallery": _gallery,
}
"""Every block by name, besides `chart:<name>`."""

CHART_ALT = {
    "main": "Score against tokens per question for each arm, with 95% intervals",
    "three-models": "Score per arm for each of the three models on their shared questions",
    "recovery-by-state": "Recovery rate by summary state for the two search arms",
    "stale-and-trap": "Stale-answer rate and trap rate per arm, with 95% intervals",
    "cycles": "Each arm's score at the first and last cycle",
    "families": "Each arm's score in each question family",
    "second-model": "Score and search rate for both models on their shared questions",
    "flip": "Flip rate between the two summary runs, by family",
}
"""Each chart's alt text."""

CHART_NEEDS = {
    "second-model": "a second-model run",
    "three-models": "a third-model run",
    "flip": "a second `summary` run",
}


def _chart(stem: str) -> Block:
    def block(sources: Sources) -> list[str]:
        light = sources.charts_dir / f"{stem}-light.svg"
        dark = sources.charts_dir / f"{stem}-dark.svg"
        if not (light.exists() and dark.exists()):
            return [f"No `{stem}` chart yet: it needs {CHART_NEEDS.get(stem, 'data')}."]
        return [
            "<picture>",
            f'  <source media="(prefers-color-scheme: dark)" srcset="{_link(dark, sources.base)}">',
            f'  <img alt="{CHART_ALT[stem]}" src="{_link(light, sources.base)}">',
            "</picture>",
        ]

    return block


def block_for(name: str) -> Block:
    """The block called `name`, or a refusal naming the ones there are."""
    if name in BLOCKS:
        return BLOCKS[name]
    if name.startswith("chart:") and name.removeprefix("chart:") in charts.CHARTS:
        return _chart(name.removeprefix("chart:"))
    known = ", ".join([*BLOCKS, *(f"chart:{stem}" for stem in charts.CHARTS)])
    raise RunError(f"no generated block called {name!r}; there are {known}")


# --- Rewriting -------------------------------------------------------------------------------


def rewrite(text: str, sources: Sources, where: str = "REPORT.md") -> str:
    """`text` with every generated block's contents replaced."""
    for number, line in enumerate(text.split("\n"), start=1):  # a "\r" fails the match
        if _NEAR_MISS.search(line) and not _MARKER.fullmatch(line):
            raise RunError(
                f"{where}:{number}: not a block marker; write `<!-- generated:NAME -->` or"
                " `<!-- /generated:NAME -->` alone on its line"
            )
    out: list[str] = []
    done = 0
    open_name: str | None = None
    for marker in _MARKER.finditer(text):
        name, closing = marker["name"], bool(marker["end"])
        line = text.count("\n", 0, marker.start()) + 1
        if not closing:
            if open_name is not None:
                raise RunError(f"{where}:{line}: block {name!r} starts inside {open_name!r}")
            out.append(text[done : marker.end()])
            open_name = name
        else:
            if open_name != name:
                raise RunError(f"{where}:{line}: block {name!r} ends but was never started")
            lines = block_for(name)(sources)
            out.append("\n\n" + "\n".join(lines) + "\n\n")
            done = marker.start()
            open_name = None
    if open_name is not None:
        raise RunError(f"{where}: block {open_name!r} is never closed")
    out.append(text[done:])
    return "".join(out)


def update(document: Path, sources: Sources) -> list[Path]:
    """Rewrite `document`'s blocks in place; return it if it changed."""
    if not document.is_file():
        raise RunError(f"no {document} to rewrite")
    text = document.read_text(encoding="utf-8")
    new = rewrite(text, sources, where=document.name)
    if new == text:
        return []
    document.write_text(new, encoding="utf-8")
    return [document]
