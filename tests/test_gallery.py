"""The trace finder and the gallery: each pattern's rule, the memory line, how answers and searches
are shown, trace references, picks and the rendered Markdown. Synthetic traces and questions, so no
dataset load; the cases and case order are swapped in where the command would load them."""

import json
from dataclasses import replace
from pathlib import Path

import pytest
from analysis_fixtures import trace

from backread_exp import cli, gallery
from backread_exp.dataset import Case, Cycle
from backread_exp.gallery import (
    Candidate,
    Located,
    Pick,
    excerpts,
    find,
    main_run,
    matches,
    memory_line,
    read_picks,
    render,
    resolve,
    show_answer,
    show_correct,
)
from backread_exp.reader import SEARCH_LIMIT, format_snippets
from backread_exp.run import RUN_INFO, RunError
from backread_exp.scoring import Probe, ProbeCategory, ProbeFormat, ValueKind
from backread_exp.trace import ToolCall, Trace, TraceWriter

CASE = "c1"
KEY = "numeric_precision/fact_incident"
FAMILY = "numeric_precision"

VALUE = Probe(
    key=KEY,
    category=ProbeCategory.FACT_RECALL,
    format=ProbeFormat.VALUE,
    question="Which incident does Larkspur's open postmortem cover?",
    answer=["INC-44681"],
    value_kind=ValueKind.IDENT,
    stale=["INC-69515"],
    traps=["INC-25756"],
    origin_cycle=0,
    family=FAMILY,
)

CHOICE = Probe(
    key="decision_override/decider",
    category=ProbeCategory.ENTITY_ATTRIBUTION,
    format=ProbeFormat.SINGLE,
    question="Who made the most recent call on the launch date?",
    options=["Tobias Reese", "Esther Lindgren", "Not stated in the conversation"],
    answer=["Tobias Reese"],
    stale=["Esther Lindgren"],
    origin_cycle=0,
    family="decision_override",
)

ANSWER_FOUND = format_snippets([("183", "The open postmortem for Larkspur covers INC-44681.")])
DECOY_FOUND = format_snippets([("217", "The open postmortem for Tidal covers INC-25756.")])


def at(arm: str, score: float, *, results: tuple[str, ...] = (), **fields: object) -> Located:
    """One trace of the question in `VALUE`, with a search per result, at a made-up line."""
    made = trace(arm, CASE, 0, KEY, FAMILY, score, format="value", **fields)  # pyright: ignore[reportArgumentType]
    calls = [
        ToolCall(id=f"toolu_{i}", name="search_conversation", input={"query": "q"}, result=r)
        for i, r in enumerate(results)
    ]
    return Located(replace(made, tool_calls=calls), Path("runs/main-fake"), 1)


def arms(*located: Located) -> dict[str, Located]:
    return {item.trace.arm: item for item in located}


def patterns(question: Probe, *located: Located) -> dict[str, list[str]]:
    """Which patterns the traces fit, and the arm of each candidate."""
    return {
        name: [c.focus.trace.arm for c in matches(name, question, arms(*located))]
        for name in gallery.PATTERNS
        if matches(name, question, arms(*located))
    }


# --- Rules ------------------------------------------------------------------------------------


def test_rescued_needs_the_answer_in_what_search_returned() -> None:
    summary = at("summary", 0.0, abstained=True)
    found = at("search", 1.0, results=("No matches.", ANSWER_FOUND))
    assert "rescued" in patterns(VALUE, summary, found)
    lucky = at("search", 1.0, results=(DECOY_FOUND,))
    assert "rescued" not in patterns(VALUE, summary, lucky)
    assert "rescued" not in patterns(VALUE, at("summary", 1.0), found)


def test_rescued_needs_every_part_of_a_list_answer() -> None:
    both = VALUE.model_copy(update={"format": ProbeFormat.LIST, "answer": ["INC-44681", "INC-1"]})
    summary = at("summary", 0.0)
    assert "rescued" not in patterns(both, summary, at("search", 1.0, results=(ANSWER_FOUND,)))
    whole = format_snippets([("1", "INC-44681 and INC-1")])
    assert "rescued" in patterns(both, summary, at("search", 1.0, results=(whole,)))


def test_rescued_leaves_out_abstention_questions() -> None:
    abstention = VALUE.model_copy(update={"category": ProbeCategory.ABSTENTION})
    found = at("search", 1.0, results=(ANSWER_FOUND,))
    assert "rescued" not in patterns(abstention, at("summary", 0.0), found)


def test_a_search_limit_message_is_not_a_search_result() -> None:
    limit = VALUE.model_copy(update={"answer": ["Answer now"]})
    found = at("search", 1.0, results=(SEARCH_LIMIT,))
    assert "rescued" not in patterns(limit, at("summary", 0.0), found)


def test_values_match_as_whole_tokens() -> None:
    holds = gallery._holds  # pyright: ignore[reportPrivateUsage]
    assert holds("The open postmortem covers INC-44681.", "inc-44681")
    assert holds("retries:\n  15 per   minute", "15 per minute")
    assert not holds("2026-01-15T02:09:18Z", "15")
    assert not holds("Uptime target is 99.95%.", "99.9")
    assert holds("Uptime target is 99.9%.", "99.9")
    assert not holds("The idea was abandoned.", "Done")
    assert not holds("anything", " ")


def test_a_turn_id_is_not_part_of_what_a_search_returned() -> None:
    number = VALUE.model_copy(update={"answer": ["158"]})
    found = at("search", 1.0, results=(format_snippets([("158", "No number here.")]),))
    assert "rescued" not in patterns(number, at("summary", 0.0), found)


def test_decoy_needs_a_stale_or_trap_answer_and_a_fetched_decoy() -> None:
    for arm in ("search", "search-nudged"):
        trapped = at(arm, 0.0, trapped=True, trap_possible=True, results=(DECOY_FOUND,))
        assert patterns(VALUE, trapped)["decoy"] == [arm]
    not_fetched = at("search", 0.0, stale=True, results=("No matches.",))
    assert "decoy" not in patterns(VALUE, not_fetched)
    plain_wrong = at("search", 0.0, results=(DECOY_FOUND,))
    assert "decoy" not in patterns(VALUE, plain_wrong)


def test_confident_wrong_is_a_wrong_answer_without_a_search() -> None:
    wrong = at("search", 0.0)
    nudged = at("search-nudged", 0.0)
    assert patterns(VALUE, wrong, nudged)["confident-wrong"] == ["search", "search-nudged"]
    assert "confident-wrong" not in patterns(VALUE, at("search", 0.0, abstained=True))
    assert "confident-wrong" not in patterns(VALUE, at("search", 0.0, results=("No matches.",)))
    assert "confident-wrong" not in patterns(VALUE, at("summary", 0.0))


def test_big_summary_won_when_both_others_were_wrong() -> None:
    big, summary, search = at("summary-big", 1.0), at("summary", 0.0), at("search", 0.0)
    found = matches("big-summary-won", VALUE, arms(big, summary, search))
    assert [c.focus for c in found] == [big]
    assert found[0].compared == (summary, search)
    assert not matches("big-summary-won", VALUE, arms(big, summary, at("search", 1.0)))
    assert not matches("big-summary-won", VALUE, arms(big, search))


def test_nudge_fixed_stale_needs_a_search_by_the_nudged_reader() -> None:
    stale = at("search", 0.0, stale=True, stale_possible=True)
    fixed = at("search-nudged", 1.0, results=("No matches.",))
    assert patterns(VALUE, stale, fixed)["nudge-fixed-stale"] == ["search-nudged"]
    assert "nudge-fixed-stale" not in patterns(VALUE, stale, at("search-nudged", 1.0))
    assert "nudge-fixed-stale" not in patterns(VALUE, at("search", 0.0), fixed)


def test_every_trace_shown_must_be_usable() -> None:
    refused = at("summary", 0.0, stop_reason="refusal")
    found = at("search", 1.0, results=(ANSWER_FOUND,))
    assert "rescued" not in patterns(VALUE, refused, found)


# --- Showing ----------------------------------------------------------------------------------


def test_answers_show_option_text_beside_each_letter() -> None:
    assert show_answer(CHOICE, "B") == "B (Esther Lindgren)"
    assert show_answer(CHOICE, ["A", "b"]) == "A (Tobias Reese), B (Esther Lindgren)"
    assert show_answer(CHOICE, "Z") == '"Z"'
    assert show_answer(CHOICE, []) == "[] (none)"
    assert show_answer(CHOICE, None) == "(no answer)"
    assert show_answer(VALUE, "INC-1") == "INC-1"
    assert show_correct(CHOICE) == "A (Tobias Reese)"
    assert show_correct(VALUE) == "INC-44681"


def test_excerpts_split_as_the_reader_joined_them() -> None:
    joined = format_snippets([("3", "one\n\ntwo"), ("17", "three")])
    assert excerpts(joined) == [("3", "one\n\ntwo"), ("17", "three")]
    assert excerpts("No matches.") == []


MEMORY = """\
## Decisions
- Larkspur: launch on March 30 (Tobias Reese).
- Larkspur: the open postmortem covers INC-44681.
- Larkspur: owner of billing is Esther Lindgren.
- Larkspur: staging uses port 8443.
- Larkspur: the session store is Redis.
"""


def test_the_memory_line_holds_the_answer_and_a_question_word() -> None:
    assert memory_line(MEMORY, VALUE) == "- Larkspur: the open postmortem covers INC-44681."


def test_an_answer_alone_does_not_pick_a_line() -> None:
    # "Tobias Reese" is on the launch line, but nothing else of the question is.
    elsewhere = CHOICE.model_copy(update={"question": "Who owns the payment gateway?"})
    assert memory_line(MEMORY, elsewhere) is None


def test_a_stale_value_picks_a_line_when_the_answer_is_missing() -> None:
    stale = VALUE.model_copy(update={"answer": ["INC-1"], "stale": ["INC-44681"]})
    assert memory_line(MEMORY, stale) == "- Larkspur: the open postmortem covers INC-44681."


def test_without_a_value_the_line_must_share_two_distinctive_words() -> None:
    session = VALUE.model_copy(update={"question": "Which store backs Larkspur's session data?"})
    assert memory_line(MEMORY, session) == "- Larkspur: the session store is Redis."
    one_word = VALUE.model_copy(update={"question": "Which port does Larkspur's gateway use?"})
    assert memory_line(MEMORY, one_word) is None
    assert memory_line("", VALUE) is None


# --- The main run, picks and rendering --------------------------------------------------------


def case(*questions: Probe) -> Case:
    return Case(CASE, 0, (Cycle(0, (), questions),))


def write_run(runs: Path, traces: list[Trace], contexts: dict[str, str]) -> Path:
    """A main run directory with the traces in order, each with its arm's context."""
    run_dir = runs / "main-fake"
    run_dir.mkdir(parents=True)
    (run_dir / RUN_INFO).write_text("{}")
    with TraceWriter(run_dir) as writer:
        for item in traces:
            ref = writer.store_context(contexts.get(item.arm, ""))
            writer.write(replace(item, context_ref=ref))
    return run_dir


def rescued_run(runs: Path) -> Path:
    summary = at("summary", 0.0, abstained=True, answer="NOT_STATED").trace
    search = at("search", 1.0, results=("No matches.", ANSWER_FOUND), answer="INC-44681").trace
    floor = at("floor", 0.0, abstained=True, answer="NOT_STATED").trace
    return write_run(runs, [floor, summary, search], {"summary": MEMORY, "search": MEMORY})


def test_traces_keep_their_line_and_reference(tmp_path: Path) -> None:
    run_dir = rescued_run(tmp_path)
    run = main_run(gallery.locate([run_dir]), [case(VALUE)], [CASE])
    [candidate] = find("rescued", run)
    assert candidate.focus.line == 3
    assert candidate.focus.ref == "main-fake/traces.jsonl.gz:3"
    assert [c.line for c in candidate.compared] == [2]


def test_a_question_twice_in_one_arm_is_refused(tmp_path: Path) -> None:
    one = at("summary", 0.0)
    with pytest.raises(RunError, match="two summary traces"):
        main_run([one, replace(one, line=2)], [case(VALUE)], [CASE])


def test_a_question_the_cases_lack_is_refused() -> None:
    with pytest.raises(RunError, match="no question"):
        main_run([at("summary", 0.0)], [case(CHOICE)], [CASE])


def test_picks_are_checked(tmp_path: Path) -> None:
    path = tmp_path / "picks.json"
    good = {"pattern": "rescued", "trace": "r/t:1", "picked": "First.", "why": "It shows."}
    path.write_text(json.dumps([good]))
    assert read_picks(path) == [Pick("rescued", "r/t:1", "First.", "It shows.")]
    for bad in (
        [{**good, "pattern": "lucky"}],
        [{**good, "why": " "}],
        [{**good, "picked": ""}],
        [{"pattern": "rescued", "trace": "r/t:1", "why": "x"}],
        [{**good, "extra": "x"}],
        [good, {**good, "trace": "r/t:2"}],
        {"rescued": good},
    ):
        path.write_text(json.dumps(bad))
        with pytest.raises(RunError):
            read_picks(path)


def test_a_pick_must_still_fit_its_pattern(tmp_path: Path) -> None:
    run = main_run(gallery.locate([rescued_run(tmp_path)]), [case(VALUE)], [CASE])
    ref = "main-fake/traces.jsonl.gz:3"
    assert resolve(Pick("rescued", ref, "x", "x"), run).focus.ref == ref
    with pytest.raises(RunError, match="does not fit the decoy pattern"):
        resolve(Pick("decoy", ref, "x", "x"), run)
    with pytest.raises(RunError, match="no trace"):
        resolve(Pick("rescued", "main-fake/traces.jsonl.gz:9", "x", "x"), run)
    with pytest.raises(RunError, match="does not fit"):  # the compared trace isn't the focus
        resolve(Pick("rescued", "main-fake/traces.jsonl.gz:2", "x", "x"), run)


def test_an_entry_shows_everything_and_links_each_trace_line(tmp_path: Path) -> None:
    runs, out = tmp_path / "runs", tmp_path / "results"
    out.mkdir()
    run = main_run(gallery.locate([rescued_run(runs)]), [case(VALUE)], [CASE])
    pick = Pick("rescued", "main-fake/traces.jsonl.gz:3", "The first.", "It came back.")
    text = render([pick], run, out)
    for name in gallery.PATTERNS:
        assert f"- **{name}**: {gallery.RULES[name]}" in text
    assert "### Search rescued the answer" in text
    assert "[`search`, line 3](../runs/main-fake/traces.jsonl.gz)" in text
    assert "[`summary`, line 2](../runs/main-fake/traces.jsonl.gz)" in text
    assert f"**Question.** {VALUE.question}" in text
    assert "> - Larkspur: the open postmortem covers INC-44681." in text
    assert text.count("**The 1,024-token memory.**") == 1  # summary and search share it
    assert '2. "q": turns 183 (correct value)' in text
    assert '1. "q": no matches' in text
    assert "**`search` answered** INC-44681: right." in text
    assert "**`summary` answered** NOT_STATED: wrong, said not stated." in text
    assert "**Correct answer.** INC-44681" in text
    assert "**How it was picked.** The first.\n\n**Why it matters.** It came back." in text


def test_search_results_are_fenced_past_their_backticks(tmp_path: Path) -> None:
    code = format_snippets([("1", "INC-44681\n````python\nx = 1\n````")])
    search = at("search", 1.0, results=(code,))
    entry = gallery.render_entry(
        Candidate("rescued", VALUE, search, (at("summary", 0.0),)),
        Pick("rescued", "", "x", "x"),
        {"0" * 64: ""},
        tmp_path,
    )
    assert entry.count("`````text") == entry.count("`````") == 1


@pytest.fixture
def no_dataset(monkeypatch: pytest.MonkeyPatch) -> None:
    """The cases and case order the commands would load, swapped for the synthetic ones."""
    monkeypatch.setattr(gallery, "load_practice", lambda: (case(VALUE),))
    monkeypatch.setattr(gallery, "manifest_case_order", lambda: [CASE])


@pytest.mark.usefixtures("no_dataset")
def test_find_traces_lists_candidates_under_their_reference(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rescued_run(tmp_path)
    assert cli.main(["find-traces", "--pattern", "rescued", "--runs", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"main-fake/traces.jsonl.gz:3  {CASE} cycle 0 {KEY} [search]\n")
    assert "  search: INC-44681 (right, 2 searches)\n" in out
    assert "  summary: NOT_STATED (wrong, said not stated)\n" in out
    assert "  correct: INC-44681\n" in out
    assert out.endswith("1 rescued candidates.\n")
    assert cli.main(["find-traces", "--pattern", "decoy", "--runs", str(tmp_path)]) == 0
    assert capsys.readouterr().out == "0 decoy candidates.\n"


def test_find_traces_without_a_main_run_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["find-traces", "--pattern", "rescued", "--runs", str(tmp_path)]) == 1
    assert "no main run" in capsys.readouterr().err


@pytest.mark.usefixtures("no_dataset")
def test_the_gallery_is_written_only_with_a_picks_file(tmp_path: Path) -> None:
    runs, out = tmp_path / "runs", tmp_path / "results"
    out.mkdir()
    main = [rescued_run(runs)]
    assert gallery.write_gallery(main, out) == []
    picks = [
        {"pattern": "rescued", "trace": "main-fake/traces.jsonl.gz:3", "picked": "x.", "why": "x."}
    ]
    (out / gallery.PICKS).write_text(json.dumps(picks))
    assert gallery.write_gallery(main, out) == [out / gallery.GALLERY]
    assert "### Search rescued the answer" in (out / gallery.GALLERY).read_text()
