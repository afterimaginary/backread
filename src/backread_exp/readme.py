"""The README's numbers, checked against the analysis and the spend ledger.

The README restates the report's headline numbers inside its own prose, where REPORT.md's
generated blocks can't go without changing how it reads. So instead of rewriting it, this
module rebuilds each sentence or table row that holds a number from `summary.json` and the
ledger, and `problems` names every one the README no longer contains word for word. The
comparisons the README states in words ("used fewer tokens per question", "`search` is
cheapest") are checked the same way: each phrase must still be in the README, and the analysis
must still bear it out. `scripts/check_report.py` runs it after `make report`, so a re-analysis
that moves a number fails `make verify` until the README says the same.

Not checked here: the search caps, summary budgets, compaction count and spend cap (constants,
not results), the estimates in "Rerun it" (from `estimate`, not the saved runs), the trace
excerpt (a trimmed copy of the gallery's first pick), and the sentences that judge without a
number: the by-cycle one ("about the same", "well ahead") and the second model's "same shape of
result".
"""

from collections.abc import Sequence
from typing import Any

from backread_exp.analyze import ARMS, fmt_num, fmt_pct, fmt_usd
from backread_exp.cost import LedgerEntry
from backread_exp.document import MAIN_SPEND, OTHER_SPEND, SPEND_PARTS, spend_parts

CHART_ORDER = ("summary", "summary-big", "search", "search-nudged", "ceiling", "floor")
"""The arms in the order the main chart's alt text lists them."""

_COUNT_WORDS = ("No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine")


def _word(n: int) -> str:
    return _COUNT_WORDS[n] if n < len(_COUNT_WORDS) else str(n)


def _signed(value: float) -> str:
    return f"{value:+.3f}"


def _cycle_gap(run: dict[str, Any], cycle: int) -> dict[str, Any] | None:
    """The run's paired `search` - `summary-big` score difference at `cycle`, if it has one."""
    return next(
        (
            e["score"]
            for e in run.get("cycle_differences", [])
            if (e["cycle"], e["a"], e["b"]) == (cycle, "search", "summary-big")
        ),
        None,
    )


def _with_interval(estimate: dict[str, Any], between: str = " ") -> str:
    return (
        f"{_signed(estimate['point'])}{between}"
        f"[{_signed(estimate['low'])}, {_signed(estimate['high'])}]"
    )


def _per_thousand(usd: float | None) -> str:
    return "n/a" if usd is None else f"${1000 * usd:.2f}"


def _usd(entries: Sequence[LedgerEntry]) -> str:
    return f"${sum(e.usd for e in entries):.2f}"


def three_models_alt(summary: dict[str, Any]) -> str:
    """The lead chart's alt text: each arm's score for the main, second and third model."""
    shared = summary["shared_all"]
    models = [summary["main"]["model"], summary["second_model"]["model"]]
    models.append(summary["third_model"]["model"])
    runs = ("main", "second_model", "third_model")
    arms = [arm for arm in ARMS if arm in shared]
    rows = [
        f"{arm} " + ", ".join(fmt_num(shared[arm][run]["score"], 2) for run in runs) for arm in arms
    ]
    return (
        f"Score per arm for each of three models on the same {shared[arms[0]]['questions']:,}"
        " questions after the fifth compaction, in the order "
        + ", ".join(models)
        + ": "
        + "; ".join(rows)
    )


def expected(
    summary: dict[str, Any], ledger: Sequence[LedgerEntry], gallery_picks: int
) -> list[str]:
    """Every fragment of the README that holds a number, as the analysis, the ledger and the
    number of gallery picks give it."""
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
        f"With a 1,024-token summary plus search, it scored {score('search')},"
        f" against {score('summary')} for the summary alone and {score('summary-big')}"
        " for a summary four times the size.",
        f"On `{model}`, the capped keyword search used",
        f"Score against mean tokens per question for each arm on {model}, with 95% intervals: "
        + ", ".join(f"{arm} {score(arm)}" for arm in CHART_ORDER),
        f"{len(main['cases'])} long synthetic working conversations",
        f"On {len(main['cases'])} long conversations, each compacted five times",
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
        "| " + " | ".join(f"`{arm}`" for arm in ARMS) + " |",
        "| " + " | ".join(_per_thousand(arms[arm]["usd_per_correct"]) for arm in ARMS) + " |",
        f"The [gallery](REPORT.md#gallery) has {_word(gallery_picks - 1).lower()} more",
    ]
    second = summary["second_model"]
    if second is not None:
        fragments += [
            f"| `{second['model']}` second-model run | {_usd(parts[labels['second-model-']])} |",
            f"A second model, `{second['model']}`, ran a smaller grid",
        ]
    third = summary.get("third_model")
    shared: dict[str, Any] = summary.get("shared_all") or {}

    def shared_score(arm: str, run: str) -> str:
        return fmt_num(shared[arm][run]["score"], 2)

    if third is not None:
        fragments += [
            f"| `{third['model']}` third-model run | {_usd(parts[labels['third-model-']])} |",
            f"`{third['model']}` repeated it",
            f"On the {shared['summary']['questions']:,} questions after the fifth compaction"
            " that all three models answered, the summary alone scored"
            f" {shared_score('summary', 'main')} on `{model}` and"
            f" {shared_score('summary', 'third_model')} on `{third['model']}`;"
            f" with search, {shared_score('search', 'main')} and"
            f" {shared_score('search', 'third_model')}.",
        ]
        if second is not None:
            fragments.append(three_models_alt(summary))
            first, last = _cycle_gap(main, 0), _cycle_gap(main, 4)
            second_last, third_last = _cycle_gap(second, 4), _cycle_gap(third, 4)
            if first and last and second_last and third_last:
                fragments += [
                    "After one, they tied: search minus the bigger summary was"
                    f" {_with_interval(first, ', 95% interval ')}. After the fifth, search was"
                    f" ahead by {_with_interval(last)} on `{model}`, and it was ahead at that"
                    f" point on all three models tried: {_with_interval(second_last)} on"
                    f" `{second['model']}` and {_with_interval(third_last)} on"
                    f" `{third['model']}`.",
                ]
            per_question = {
                arm: fmt_usd(second["arms"][arm]["usd_per_question"])
                for arm in ("search", "summary-big")
            }
            fragments.append(
                f"On `{second['model']}` it cost slightly more per question"
                f" ({per_question['search']} against {per_question['summary-big']})"
                " but less per correct answer"
            )
    return fragments


SECOND_MODEL_MENTION = "second-model run"
"""How the README names the second-model run, which needs a second model in the summary."""


THIRD_MODEL_MENTION = "third-model run"
"""How the README names the third-model run, which needs one in the summary."""


def comparisons(summary: dict[str, Any]) -> dict[str, bool]:
    """Each comparison the README states in words, by its phrase, and whether it holds."""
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

    second = summary.get("second_model")
    second_arms: dict[str, Any] = second["arms"] if second else {}

    def second_costs_more_per_question() -> bool:
        if not second_arms:
            return False
        search, big = (second_arms[a]["usd_per_question"] for a in ("search", "summary-big"))
        return search > big

    def second_cheaper_per_correct() -> bool:
        if not second_arms:
            return False
        search, big = (second_arms[a]["usd_per_correct"] for a in ("search", "summary-big"))
        return search is not None and big is not None and search < big

    gaps = [
        _cycle_gap(run, cycle)
        for run, cycle in ((summary["main"], 4), (second, 4), (summary.get("third_model"), 4))
        if run is not None
    ]
    first_gap = _cycle_gap(summary["main"], 0)

    better = [a for a in arms if arms[a]["score"]["point"] > arms["summary"]["score"]["point"]]
    third = summary.get("third_model")
    third_arms: dict[str, Any] = third["arms"] if third else {}

    def third_close_in_cost() -> bool:
        if not third_arms:
            return False
        search, big = (third_arms[a]["usd_per_correct"] for a in ("search", "summary-big"))
        return search is not None and big is not None and abs(search - big) <= 0.05 * big

    return {
        "used fewer tokens per question than the bigger summary": tokens("search")
        < tokens("summary-big"),
        "and cost less per correct answer.": per_correct("search") < per_correct("summary-big"),
        "| It cost more (": tokens("search-nudged") > tokens("search"),
        "came out slightly higher, not lower": stale["point"] > 0,
        "a difference within noise": stale["low"] <= 0 <= stale["high"],
        "`summary` is cheapest per correct answer": cheapest(list(arms)) == "summary",
        "`floor` scores zero": arms["floor"]["score"]["point"] == 0,
        "Among the arms that score higher, `search` is cheapest.": bool(better)
        and cheapest(better) == "search",
        "A stronger reader doesn't remove the need.": bool(third_arms)
        and third_arms["search"]["score"]["point"] > third_arms["summary-big"]["score"]["point"],
        "search cost about as much per correct answer as the bigger summary": third_close_in_cost(),
        "After one, they tied": first_gap is not None
        and first_gap["low"] is not None
        and first_gap["low"] <= 0 <= first_gap["high"],
        "it was ahead at that point on all three models tried": len(gaps) == 3
        and all(g is not None and g["low"] is not None and g["low"] > 0 for g in gaps),
        "Only on Haiku was search cheaper on every measure.": tokens("search")
        < tokens("summary-big")
        and arms["search"]["usd_per_question"] < arms["summary-big"]["usd_per_question"]
        and per_correct("search") < per_correct("summary-big")
        and second_costs_more_per_question()
        and third_close_in_cost(),
        "but less per correct answer": second_cheaper_per_correct(),
    }


def problems(
    text: str, summary: dict[str, Any], ledger: Sequence[LedgerEntry], gallery_picks: int
) -> list[str]:
    """Why `text`, the README, disagrees with the analysis, the ledger and the number of gallery
    picks; empty if it doesn't."""
    found = [
        f"expected, word for word: {fragment}"
        for fragment in [*expected(summary, ledger, gallery_picks), *comparisons(summary)]
        if fragment not in text
    ]
    found += [
        f"says {phrase!r}, which the analysis no longer bears out"
        for phrase, holds in comparisons(summary).items()
        if phrase in text and not holds
    ]
    if summary["second_model"] is None and SECOND_MODEL_MENTION in text:
        found.append(f"mentions a {SECOND_MODEL_MENTION}, but the summary has no second model")
    if summary.get("third_model") is None and THIRD_MODEL_MENTION in text:
        found.append(f"mentions a {THIRD_MODEL_MENTION}, but the summary has no third model")
    return found
