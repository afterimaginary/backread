"""The README's numbers, checked against the analysis and the spend ledger.

The README restates the report's headline numbers inside its own prose, where REPORT.md's
generated blocks can't go without changing how it reads. So instead of rewriting it, this
module rebuilds each sentence or table row that holds a number from `summary.json` and the
ledger, and `problems` names every one the README no longer contains word for word. It also
checks the comparisons the README states in words ("used fewer tokens per question", "`search`
is cheapest"). `scripts/check_report.py` runs it after `make report`, so a re-analysis that
moves a number fails `make verify` until the README says the same.

Not checked here: the search caps and summary budgets (harness constants, not results), the
estimates in "Rerun it" (from `estimate`, not the saved runs), the trace excerpt (a trimmed copy
of the gallery's first pick), and the by-cycle sentence, which says "about the same" and "well
ahead" without a number.
"""

from collections.abc import Sequence
from typing import Any

from backread_exp.analyze import fmt_num, fmt_pct
from backread_exp.cost import LedgerEntry
from backread_exp.document import MAIN_SPEND, OTHER_SPEND, SPEND_PARTS, spend_parts

CHART_ORDER = ("summary", "summary-big", "search", "search-nudged", "ceiling", "floor")
"""The arms in the order the main chart's alt text lists them."""

_COUNT_WORDS = ("No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine")


def _word(n: int) -> str:
    return _COUNT_WORDS[n] if n < len(_COUNT_WORDS) else str(n)


def _signed(value: float) -> str:
    return f"{value:+.3f}"


def _per_thousand(usd: float | None) -> str:
    return "n/a" if usd is None else f"${1000 * usd:.2f}"


def _usd(entries: Sequence[LedgerEntry]) -> str:
    return f"${sum(e.usd for e in entries):.2f}"


def expected(summary: dict[str, Any], ledger: Sequence[LedgerEntry]) -> list[str]:
    """Every fragment of the README that holds a number, as the analysis and ledger give it."""
    main = summary["main"]
    arms: dict[str, Any] = main["arms"]
    model = main["model"]

    def score(arm: str, places: int = 2) -> str:
        return fmt_num(arms[arm]["score"]["point"], places)

    h = {item["hypothesis"]: item for item in summary["hypotheses"]}
    h1, h2, h3, h4 = h[1], h[2], h[3], h[4]
    diff = h1["score_difference"]
    per_arm = sorted({a["questions"] for a in arms.values()})
    passed = sum(item["verdict"] == "pass" for item in summary["hypotheses"])
    labels = dict(SPEND_PARTS)
    parts = spend_parts(ledger)
    memories = parts[labels["memories-"]]
    total = sum(e.usd for e in ledger)
    fragments = [
        f"a 1,024-token summary plus search scored {score('search')}, against {score('summary')}"
        f" for the summary alone and {score('summary-big')} for a summary four times the size.",
        f"That is on `{model}`, with a capped keyword search",
        f"Score against mean tokens per question for each arm on {model}, with 95% intervals: "
        + ", ".join(f"{arm} {score(arm)}" for arm in CHART_ORDER),
        f"{len(main['cases'])} long synthetic working conversations",
        f"The main run asked {' or '.join(f'{n:,}' for n in per_arm)} questions in each arm.",
        f"{_word(len(h))} hypotheses were fixed in [PLAN.md](PLAN.md) before any paid run."
        f" {_word(passed)} passed.",
        f"| **{h1['verdict']}** | {_signed(diff['point'])}, 95% interval"
        f" [{fmt_num(diff['low'])}, {fmt_num(diff['high'])}] |",
        f"| **{h2['verdict']}** | When the summary had left the answer out, the reader searched"
        f" on {fmt_pct(h2['search_rate']['missing'])} of questions and got"
        f" {fmt_pct(h2['recovery_rate']['missing'])} right; when the summary had given a wrong"
        f" answer, it searched on {fmt_pct(h2['search_rate']['misled'])} and got"
        f" {fmt_pct(h2['recovery_rate']['misled'])} right |",
        f"| **{h3['verdict']}** | It cost more"
        f" ({h3['tokens_per_question']['search-nudged']:,.0f} tokens per question against"
        f" {h3['tokens_per_question']['search']:,.0f}), but its stale-answer rate came out"
        f" slightly higher, not lower: {fmt_pct(arms['search-nudged']['stale_rate']['point'])}"
        f" against {fmt_pct(arms['search']['stale_rate']['point'])}, a difference within noise |",
        f"| **{h4['verdict']}** | {fmt_num(h4['score']['summary-big'])}, between `summary`'s"
        f" {fmt_num(h4['score']['summary'])} and `ceiling`'s {fmt_num(h4['score']['ceiling'])} |",
        f"including the ${total:.0f} already in it.",
        f"${total:.2f} for the whole project, from the spend ledger:",
        f"| Summaries ({len(memories):,} compactor calls) | {_usd(memories)} |",
        f"| `{model}` grid: main run with pilot, plus a second `summary` run |"
        f" {_usd(parts[MAIN_SPEND] + parts[labels['summary-rerun-']])} |",
        f"| {OTHER_SPEND} | {_usd(parts[OTHER_SPEND])} |",
        "| " + " | ".join(f"`{arm}`" for arm in arms) + " |",
        "| " + " | ".join(_per_thousand(a["usd_per_correct"]) for a in arms.values()) + " |",
    ]
    second = summary["second_model"]
    if second is not None:
        fragments += [
            f"| `{second['model']}` second-model run | {_usd(parts[labels['second-model-']])} |",
            f"A second model, `{second['model']}`, ran a smaller grid",
        ]
    return fragments


def _comparisons(summary: dict[str, Any]) -> list[str]:
    """The README's comparisons in words that the analysis no longer bears out."""
    arms: dict[str, Any] = summary["main"]["arms"]
    h3 = next(item for item in summary["hypotheses"] if item["hypothesis"] == 3)
    stale = h3["stale_rate_difference"]

    def tokens(arm: str) -> float:
        return arms[arm]["tokens_per_question"]

    def per_correct(arm: str) -> float:
        cost = arms[arm]["usd_per_correct"]
        return float("inf") if cost is None else cost

    def cheapest(among: Sequence[str]) -> str:
        return min(among, key=per_correct)

    better = [a for a in arms if arms[a]["score"]["point"] > arms["summary"]["score"]["point"]]
    claims = {
        "`search` used fewer tokens per question than `summary-big`": tokens("search")
        < tokens("summary-big"),
        "`search` cost less per correct answer than `summary-big`": per_correct("search")
        < per_correct("summary-big"),
        "`search-nudged` cost more tokens per question than `search`": tokens("search-nudged")
        > tokens("search"),
        "`search-nudged`'s stale-answer rate came out higher than `search`'s": stale["point"] > 0,
        "that stale-answer difference is within noise": stale["low"] <= 0 <= stale["high"],
        "`summary` is cheapest per correct answer": cheapest(list(arms)) == "summary",
        "`floor` scores zero": arms["floor"]["score"]["point"] == 0,
        "among the arms that score higher than `summary`, `search` is cheapest": bool(better)
        and cheapest(better) == "search",
    }
    return [claim for claim, holds in claims.items() if not holds]


def problems(text: str, summary: dict[str, Any], ledger: Sequence[LedgerEntry]) -> list[str]:
    """Why `text`, the README, disagrees with the analysis and ledger; empty if it doesn't."""
    found = [
        f"expected, word for word: {fragment}"
        for fragment in expected(summary, ledger)
        if fragment not in text
    ]
    found += [f"says {claim}, which no longer holds" for claim in _comparisons(summary)]
    return found
