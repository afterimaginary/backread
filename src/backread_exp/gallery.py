"""The trace finder and the gallery: real traces that show what each arm did, picked by rule.

    uv run python -m backread_exp find-traces --pattern rescued      # from results/runs/
    uv run python -m backread_exp find-traces --pattern decoy --runs data/cache/offline/runs

`find-traces` lists every question in the main run that fits one pattern, each under the
reference of the trace it is about: `<run>/traces.jsonl.gz:<line>`, the trace's line in its run's
trace file. A pattern is a mechanical rule over the traces and the question (`RULES`); nothing is
judged. The gallery is the picks: a JSON list in `gallery-picks.json`, one object per entry with
its `pattern`, the `trace` reference `find-traces` printed, `picked`, the mechanical tie-break that
chose it among the pattern's candidates, and `why`, one sentence on why it matters. `render` checks
every pick still fits its pattern and writes each as a short block: the question, the relevant line
of each memory involved, every search and its excerpts, the answers, the correct answer and both
sentences, with a link to every trace line it shows. `report` renders
`gallery.md` whenever the picks file is beside its output. The format is in docs/gallery.md.
"""

import argparse
import json
import os
import re
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from backread_exp.analyze import (
    SEARCH_ARMS,
    QuestionKey,
    is_correct,
    is_usable,
    manifest_case_order,
    question_key,
    searches,
)
from backread_exp.arms import BIG_BUDGET, SMALL_BUDGET
from backread_exp.dataset import Case, Question, load_practice
from backread_exp.grid import positive
from backread_exp.reader import SEARCH_LIMIT
from backread_exp.run import REPO_ROOT, RunError
from backread_exp.runs import find_runs
from backread_exp.scoring import ProbeCategory, ProbeFormat
from backread_exp.trace import TRACES, Trace, read_contexts, read_traces

RUNS_DIR = REPO_ROOT / "results" / "runs"
PICKS = "gallery-picks.json"
GALLERY = "gallery.md"

PATTERNS = ("rescued", "decoy", "confident-wrong", "big-summary-won", "nudge-fixed-stale")

RULES: dict[str, str] = {
    "rescued": "`summary` answered wrong, `search` answered right, and one of `search`'s searches"
    ' returned every part of the correct answer (so never a question whose answer is "not'
    ' stated" or none of the options).',
    "decoy": "A search arm gave a stale or trap answer, and one of its searches returned an"
    " excerpt holding a stale or trap value.",
    "confident-wrong": "A search arm answered wrong without searching, and its answer was not"
    ' "not stated".',
    "big-summary-won": "`summary-big` answered right while `summary` and `search` both answered"
    " wrong.",
    "nudge-fixed-stale": "`search` gave a stale answer, and `search-nudged` searched at least"
    " once and answered right.",
}
"""Each pattern's rule, as the gallery states it. Every trace involved must have a usable answer,
and `rescued` leaves out abstention questions, since no excerpt can hold "not stated"."""

TITLES: dict[str, str] = {
    "rescued": "Search rescued the answer",
    "decoy": "Search fetched a decoy",
    "confident-wrong": "Confidently wrong, never searched",
    "big-summary-won": "The bigger summary won",
    "nudge-fixed-stale": "The nudge fixed a stale answer",
}

MEMORY_ARMS = {
    "summary": SMALL_BUDGET,
    "search": SMALL_BUDGET,
    "search-nudged": SMALL_BUDGET,
    "summary-big": BIG_BUDGET,
}
"""The arms whose context is a memory, with its token budget."""


@dataclass(frozen=True)
class Located:
    """A trace and its line in its run's trace file, from 1."""

    trace: Trace
    run_dir: Path
    line: int

    @property
    def ref(self) -> str:
        """`<run>/traces.jsonl.gz:<line>`. Always the closed file's name: an open run's plain
        `traces.jsonl` has the same lines, so a reference stays valid once the run closes."""
        return f"{self.run_dir.name}/{TRACES}.gz:{self.line}"


type Arms = Mapping[str, Located]
"""One question's traces in the main run, by arm."""


@dataclass(frozen=True)
class Candidate:
    """One question that fits a pattern: the trace it is about, then the traces it compares."""

    pattern: str
    question: Question
    focus: Located
    compared: tuple[Located, ...]

    @property
    def traces(self) -> tuple[Located, ...]:
        return (self.focus, *self.compared)


# --- Rules ------------------------------------------------------------------------------------


def _norm(text: str) -> str:
    return " ".join(text.casefold().split())


def _holds(text: str, value: str) -> bool:
    """A text holds a value: the value appears in it as a whole token, ignoring case and runs of
    whitespace. Whole means not inside a longer word, number or identifier, so "15" isn't held by
    "2026-01-15" and "99.9" isn't held by "99.95"; a sentence's full stop may follow it."""
    if not value.strip():
        return False
    token = rf"(?<![\w.-]){re.escape(_norm(value))}(?![\w-]|\.\w)"
    return re.search(token, _norm(text)) is not None


def _returned(trace: Trace) -> list[str]:
    """What each search returned: its excerpts' text, without the turn ids."""
    return [
        "\n\n".join(text for _, text in excerpts(call.result))
        for call in trace.tool_calls
        if call.result != SEARCH_LIMIT
    ]


def _wrong(trace: Trace) -> bool:
    return not is_correct(trace)


def _rescued(question: Question, arms: Arms) -> list[Candidate]:
    summary, search = arms.get("summary"), arms.get("search")
    if summary is None or search is None or question.answer == [] or _abstention(question):
        return []
    holds = any(
        all(_holds(result, value) for value in question.answer)
        for result in _returned(search.trace)
    )
    if _wrong(summary.trace) and is_correct(search.trace) and holds:
        return [Candidate("rescued", question, search, (summary,))]
    return []


def _decoys(question: Question) -> list[str]:
    return [*question.stale, *question.traps]


def _decoy(question: Question, arms: Arms) -> Iterable[Candidate]:
    for arm in SEARCH_ARMS:
        located = arms.get(arm)
        if located is None:
            continue
        result = located.trace.result
        fetched = any(
            _holds(text, value) for text in _returned(located.trace) for value in _decoys(question)
        )
        if (result.stale or result.trapped) and fetched:
            yield Candidate("decoy", question, located, ())


def _confident_wrong(question: Question, arms: Arms) -> Iterable[Candidate]:
    for arm in SEARCH_ARMS:
        located = arms.get(arm)
        if located is None:
            continue
        trace = located.trace
        if searches(trace) == 0 and _wrong(trace) and not trace.result.abstained:
            yield Candidate("confident-wrong", question, located, ())


def _big_summary_won(question: Question, arms: Arms) -> list[Candidate]:
    big, summary, search = arms.get("summary-big"), arms.get("summary"), arms.get("search")
    if big is None or summary is None or search is None:
        return []
    if is_correct(big.trace) and _wrong(summary.trace) and _wrong(search.trace):
        return [Candidate("big-summary-won", question, big, (summary, search))]
    return []


def _nudge_fixed_stale(question: Question, arms: Arms) -> list[Candidate]:
    nudged, search = arms.get("search-nudged"), arms.get("search")
    if nudged is None or search is None:
        return []
    if search.trace.result.stale and searches(nudged.trace) > 0 and is_correct(nudged.trace):
        return [Candidate("nudge-fixed-stale", question, nudged, (search,))]
    return []


def _abstention(question: Question) -> bool:
    return question.category == ProbeCategory.ABSTENTION


MATCHERS: dict[str, Callable[[Question, Arms], Iterable[Candidate]]] = {
    "rescued": _rescued,
    "decoy": _decoy,
    "confident-wrong": _confident_wrong,
    "big-summary-won": _big_summary_won,
    "nudge-fixed-stale": _nudge_fixed_stale,
}


def matches(pattern: str, question: Question, arms: Arms) -> list[Candidate]:
    """The candidates one question gives for a pattern: none, or one per arm that fits it.

    Every trace a candidate shows must have a usable answer; a refusal or a cut-off reply teaches
    nothing about searching.
    """
    return [
        candidate
        for candidate in MATCHERS[pattern](question, arms)
        if all(is_usable(located.trace) for located in candidate.traces)
    ]


# --- Finding ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class MainRun:
    """The main run's traces by question and arm, in case order, and the questions they ask."""

    questions: dict[QuestionKey, dict[str, Located]]
    asked: dict[QuestionKey, Question]


def locate(run_dirs: Sequence[Path]) -> list[Located]:
    """Every trace in the run directories, with its line."""
    return [
        Located(trace, run_dir, line)
        for run_dir in run_dirs
        for line, trace in enumerate(read_traces(run_dir), start=1)
    ]


def main_run(
    located: Iterable[Located], cases: Iterable[Case], case_order: Sequence[str]
) -> MainRun:
    """Group traces by question, in case order, and look up each question. Refuses a question
    answered twice in one arm, or a question the cases don't have."""
    position = {case_id: index for index, case_id in enumerate(case_order)}
    by_question: dict[QuestionKey, dict[str, Located]] = {}
    for item in located:
        arms = by_question.setdefault(question_key(item.trace), {})
        if item.trace.arm in arms:
            raise RunError(f"two {item.trace.arm} traces for {question_key(item.trace)}")
        arms[item.trace.arm] = item
    asked = _questions(cases, by_question)
    ordered = sorted(by_question, key=lambda key: (position.get(key[0], len(position)), *key[1:]))
    return MainRun({key: by_question[key] for key in ordered}, asked)


def _questions(cases: Iterable[Case], keys: Iterable[QuestionKey]) -> dict[QuestionKey, Question]:
    by_case = {case.case_id: case for case in cases}
    asked: dict[QuestionKey, Question] = {}
    for key in keys:
        case_id, cycle, probe_key = key
        case = by_case.get(case_id)
        questions = case.cycles[cycle].questions if case and cycle < len(case.cycles) else ()
        found = next((q for q in questions if q.key == probe_key), None)
        if found is None:
            raise RunError(f"no question {probe_key!r} at cycle {cycle} of case {case_id}")
        asked[key] = found
    return asked


def find(pattern: str, run: MainRun) -> list[Candidate]:
    """Every candidate for a pattern, in case order, then cycle, question key and arm."""
    return [
        candidate
        for key, arms in run.questions.items()
        for candidate in matches(pattern, run.asked[key], arms)
    ]


def load_main(run_dirs: Sequence[Path]) -> MainRun:
    """The main run from its run directories, with the questions its traces ask."""
    return main_run(locate(run_dirs), load_practice(), manifest_case_order())


# --- Showing answers --------------------------------------------------------------------------


def _letter(index: int) -> str:
    return chr(ord("A") + index)


def _option(question: Question, letter: object) -> str:
    if isinstance(letter, str) and len(letter.strip()) == 1:
        index = ord(letter.strip().upper()) - ord("A")
        if 0 <= index < len(question.options):
            return f"{_letter(index)} ({question.options[index]})"
    return json.dumps(letter, ensure_ascii=False)


def show_answer(question: Question, answer: object) -> str:
    """A reader's answer in words: option letters with their text, values as given."""
    if answer is None:
        return "(no answer)"
    choice = question.format in (ProbeFormat.SINGLE, ProbeFormat.MULTI)
    if isinstance(answer, list):
        items: list[object] = list(answer)  # pyright: ignore[reportUnknownArgumentType]
        if not items:
            return "[] (none)"
        shown = [_option(question, item) if choice else _value(item) for item in items]
        return ", ".join(shown)
    return _option(question, answer) if choice else _value(answer)


def _value(value: object) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def show_correct(question: Question) -> str:
    """The correct answer in words, with its option letters for a choice question."""
    if not question.answer:
        return "[] (none)"
    if question.format in (ProbeFormat.SINGLE, ProbeFormat.MULTI):
        return ", ".join(
            f"{_letter(question.options.index(text))} ({text})"
            if text in question.options
            else text
            for text in question.answer
        )
    return ", ".join(question.answer)


def verdict(trace: Trace) -> str:
    result = trace.result
    if is_correct(trace):
        return "right"
    if result.stale:
        return "wrong, stale"
    if result.trapped:
        return "wrong, a trap"
    if result.abstained:
        return "wrong, said not stated"
    return "wrong"


# --- The memory line --------------------------------------------------------------------------

_WORD = re.compile(r"[a-z0-9][a-z0-9-]{3,}")
_COMMON = frozenset(
    [
        "which",
        "what",
        "when",
        "where",
        "that",
        "this",
        "these",
        "those",
        "there",
        "their",
        "with",
        "from",
        "have",
        "does",
        "were",
        "about",
        "into",
        "most",
        "recent",
        "currently",
        "every",
        "select",
        "ignore",
        "apply",
        "applies",
        "conversation",
        "stated",
        "only",
        "other",
        "ideas",
        "adopted",
        "rules",
        "rule",
        "project",
    ]
)
MIN_SHARED = 2
NO_LINE = "*No line holds a value and shares a distinctive word with the question, or shares two.*"


def _words(text: str) -> set[str]:
    return {word for word in _WORD.findall(text.casefold()) if word not in _COMMON}


def memory_line(memory: str, question: Question) -> str | None:
    """The memory's line most relevant to a question, picked mechanically.

    Only the question's distinctive words count: words of four or more letters, common question
    words left out, that appear on at most a quarter of the memory's lines, or on one line in a
    memory of fewer than eight (so a project name on every line doesn't). Lines are ranked by
    whether they share a distinctive word and hold part of the correct answer, then whether they
    share one and hold a stale or trap value, then by how many distinctive words they share; the
    first best line wins. None if the best line holds no
    value and shares fewer than `MIN_SHARED` words. That can mean the memory left the question
    out, or that its line words it differently (a choice question often names its subject only in
    the options).
    """
    lines = [line.strip() for line in memory.splitlines() if line.strip()]
    if not lines:
        return None
    seen = Counter(word for line in lines for word in _words(line))
    distinctive = {
        word for word in _words(question.question) if seen[word] <= max(1, len(lines) // 4)
    }

    def rank(line: str) -> tuple[bool, bool, int]:
        shared = len(distinctive & _words(line))
        answer = shared > 0 and any(_holds(line, value) for value in question.answer)
        decoy = shared > 0 and any(_holds(line, value) for value in _decoys(question))
        return answer, decoy, shared

    best = max(lines, key=rank)
    answer, decoy, shared = rank(best)
    return best if answer or decoy or shared >= MIN_SHARED else None


# --- Rendering --------------------------------------------------------------------------------


PICK_KEYS = ("pattern", "trace", "picked", "why")


@dataclass(frozen=True)
class Pick:
    pattern: str
    trace: str
    picked: str
    why: str


def read_picks(path: Path) -> list[Pick]:
    """The picks file: a JSON list of objects with `pattern`, `trace`, `picked` and `why`."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise RunError(f"{path}: a list of picks, not {type(data).__name__}")
    picks: list[Pick] = []
    for item in data:  # pyright: ignore[reportUnknownVariableType]
        if not isinstance(item, dict) or set(item) != set(PICK_KEYS):  # pyright: ignore[reportUnknownArgumentType]
            raise RunError(
                f"{path}: each pick has exactly pattern, trace, picked and why: {item!r}"
            )
        pick = Pick(**{key: str(value) for key, value in item.items()})  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
        if pick.pattern not in PATTERNS:
            raise RunError(f"{path}: unknown pattern {pick.pattern!r}")
        for key in ("picked", "why"):
            if not getattr(pick, key).strip():
                raise RunError(f"{path}: the {pick.pattern} pick needs {key}")
        if any(other.pattern == pick.pattern for other in picks):
            raise RunError(f"{path}: one pick per pattern, and {pick.pattern} has two")
        picks.append(pick)
    return picks


def resolve(pick: Pick, run: MainRun) -> Candidate:
    """The candidate a pick names, refused if its trace no longer fits the pattern."""
    for key, arms in run.questions.items():
        if any(located.ref == pick.trace for located in arms.values()):
            for candidate in matches(pick.pattern, run.asked[key], arms):
                if candidate.focus.ref == pick.trace:
                    return candidate
            raise RunError(f"{pick.trace} does not fit the {pick.pattern} pattern")
    raise RunError(f"no trace {pick.trace} in the main run")


def _link(located: Located, out_dir: Path) -> str:
    target = located.run_dir / f"{TRACES}.gz"
    if not target.exists() and (located.run_dir / TRACES).exists():
        target = located.run_dir / TRACES
    href = Path(os.path.relpath(target, out_dir)).as_posix()
    return f"[`{located.trace.arm}`, line {located.line}]({href})"


def _quote(text: str) -> list[str]:
    return [f"> {line}" if line else ">" for line in text.splitlines()]


def _fenced(text: str) -> list[str]:
    """Text in a code block whose fence is longer than any run of backticks inside it."""
    fence = "`" * max([3, *(len(run) + 1 for run in re.findall(r"`+", text))])
    return [f"{fence}text", *text.splitlines(), fence]


_EXCERPT = re.compile(r"(?:^|\n\n)turn (\S+): ")


def excerpts(result: str) -> list[tuple[str, str]]:
    """A search result's excerpts as (turn id, text), as `reader.format_snippets` joined them."""
    parts = _EXCERPT.split(result)
    return list(zip(parts[1::2], parts[2::2], strict=True)) if parts[0] == "" else []


def _turns(question: Question, result: str) -> str:
    """The turns a search returned, each marked if it holds a correct, stale or trap value."""
    shown: list[str] = []
    for turn, text in excerpts(result):
        marks = [
            mark
            for mark, values in (
                ("correct value", question.answer),
                ("stale or trap value", _decoys(question)),
            )
            if any(_holds(text, value) for value in values)
        ]
        shown.append(f"{turn} ({', '.join(marks)})" if marks else turn)
    return f"turns {', '.join(shown)}" if shown else "no matches"


def _searches(question: Question, located: Located) -> list[str]:
    calls = [call for call in located.trace.tool_calls if call.result != SEARCH_LIMIT]
    if not calls:
        return []
    times = "once" if len(calls) == 1 else f"{len(calls)} times"
    lines = [f"**`{located.trace.arm}` searched {times}.**", ""]
    returned: list[str] = []
    for number, call in enumerate(calls, start=1):
        query = json.dumps(call.input.get("query", ""), ensure_ascii=False)
        lines.append(f"{number}. {query}: {_turns(question, call.result)}")
        returned += [f"Search {number}, {query}:", "", *_fenced(call.result), ""]
    summary = "What the search returned" if len(calls) == 1 else "What the searches returned"
    return [*lines, "", f"<details><summary>{summary}</summary>", "", *returned, "</details>", ""]


def render_entry(
    candidate: Candidate, pick: Pick, contexts: Mapping[str, str], out_dir: Path
) -> list[str]:
    """One gallery entry as Markdown lines."""
    question, focus = candidate.question, candidate.focus.trace
    case_id, cycle, key = question_key(focus)
    links = " · ".join(_link(located, out_dir) for located in candidate.traces)
    lines = [
        f"### {TITLES[candidate.pattern]}",
        "",
        f"Case `{case_id}`, cycle {cycle}, question `{key}`. Traces: {links}.",
        "",
        f"**Question.** {question.question}",
        "",
    ]
    seen: set[str] = set()
    for located in candidate.traces:
        trace = located.trace
        budget = MEMORY_ARMS.get(trace.arm)
        if budget is None or trace.context_ref in seen:
            continue
        seen.add(trace.context_ref)
        line = memory_line(contexts[trace.context_ref], question)
        lines.append(f"**The {budget:,}-token memory.**")
        lines += ["", *(_quote(line) if line else [NO_LINE]), ""]
    for located in candidate.traces:
        lines += _searches(question, located)
    for located in candidate.traces:
        trace = located.trace
        answer = show_answer(question, trace.answer)
        lines += [f"**`{trace.arm}` answered** {answer}: {verdict(trace)}.", ""]
    lines += [f"**Correct answer.** {show_correct(question)}", ""]
    lines += [f"**How it was picked.** {pick.picked}", "", f"**Why it matters.** {pick.why}", ""]
    return lines


def render(picks: Sequence[Pick], run: MainRun, out_dir: Path) -> str:
    """The gallery as Markdown: the selection rules, then one entry per pick."""
    candidates = [(pick, resolve(pick, run)) for pick in picks]
    contexts: dict[str, str] = {}
    for run_dir in sorted({located.run_dir for _, c in candidates for located in c.traces}):
        contexts |= read_contexts(run_dir)
    lines = [
        "## Gallery",
        "",
        "Real traces from the main run, one per pattern. Each was picked from the questions"
        " that fit its pattern's rule, which"
        " `uv run python -m backread_exp find-traces --pattern <name>` lists; a trace is valid"
        " only when all of its arms gave a usable answer:",
        "",
        *(f"- **{name}**: {RULES[name]}" for name in PATTERNS),
        "",
        "A value is held by a text when it appears in it as a whole token (not inside a longer"
        " word, number or identifier), ignoring case and spacing; turn ids don't count. The memory"
        " line shown is the best of the memory's lines that share a distinctive word with the"
        " question (four or more letters, on at most a quarter of the memory's lines, or one line"
        " in a memory of fewer than eight): first one"
        " holding part of the correct answer, then one holding a stale or trap value, then the"
        " one sharing the most such words, if it shares two. Each search lists the turns it"
        " returned and marks those holding a correct, stale or trap value. Each trace link names"
        " the arm and the trace's line in its run's gzipped trace file. Each entry says how it"
        " was picked: the first of its pattern's candidates, in the order `find-traces` lists"
        " them, that meets the stated condition.",
        "",
    ]
    for pick, candidate in candidates:
        lines += render_entry(candidate, pick, contexts, out_dir)
    return "\n".join(lines).rstrip() + "\n"


def write_gallery(main: Sequence[Path], out_dir: Path) -> list[Path]:
    """Render `gallery.md` from the main run's directories and the picks file in `out_dir`, if
    there is one; return what was written."""
    picks_file = out_dir / PICKS
    if not picks_file.exists():
        return []
    text = render(read_picks(picks_file), load_main(main), out_dir)
    path = out_dir / GALLERY
    path.write_text(text, encoding="utf-8")
    return [path]


# --- Command ----------------------------------------------------------------------------------


def show_candidate(candidate: Candidate) -> list[str]:
    """One candidate as find-traces prints it: its reference, then the question and answers."""
    question, focus = candidate.question, candidate.focus
    case_id, cycle, key = question_key(focus.trace)
    lines = [
        f"{focus.ref}  {case_id} cycle {cycle} {key} [{focus.trace.arm}]",
        f"  Q: {question.question}",
    ]
    for located in candidate.traces:
        trace = located.trace
        shown = show_answer(question, trace.answer)
        counted = searches(trace)
        searched = (
            f", {counted} search{'es' if counted != 1 else ''}"
            if trace.tool_calls or trace.arm in SEARCH_ARMS
            else ""
        )
        lines.append(f"  {trace.arm}: {shown} ({verdict(trace)}{searched})")
    lines.append(f"  correct: {show_correct(question)}")
    return lines


def add_parser(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:  # pyright: ignore[reportPrivateUsage]
    parser = commands.add_parser(
        "find-traces",
        help="list the main run's traces that fit a gallery pattern",
        description="List every question in the main run that fits a pattern, under the trace "
        "reference a gallery pick names. Patterns: "
        + " ".join(f"{name}: {RULES[name]}" for name in PATTERNS),
    )
    parser.add_argument("--pattern", choices=PATTERNS, required=True)
    parser.add_argument(
        "--runs", type=Path, default=RUNS_DIR, help="the run directories' parent (results/runs)"
    )
    parser.add_argument("--limit", type=positive, default=None, help="print at most this many")
    parser.set_defaults(command=command)


def command(args: argparse.Namespace) -> int:
    try:
        found = find(args.pattern, load_main(find_runs(args.runs).main))
    except RunError as error:
        print(f"find-traces: error: {error}", file=sys.stderr)
        return 1
    shown = found[: args.limit] if args.limit is not None else found
    for candidate in shown:
        print("\n".join(show_candidate(candidate)))
        print()
    print(
        f"{len(found)} {args.pattern} candidates"
        + (f", {len(shown)} shown." if len(shown) < len(found) else ".")
    )
    return 0
