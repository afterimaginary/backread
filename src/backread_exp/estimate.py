"""What a run is expected to cost, per arm, before any question is asked.

Each case and cycle's first request is counted as the reader would send it, through a
`TokenCounter`: `ApiCounter` asks the API's free token-counting endpoint and `CharCounter`
divides characters by `CHARS_PER_TOKEN`, with no network. What can't be counted before the run,
the reader's output and how often it searches, comes from `cost.Assumptions`, measured from saved
traces of the same model and effort. Then:

- arms without search send one request per question;
- the search arms send one more per tool round, each resending the prompt, the earlier replies
  and the search results, with questions split by rounds as the measured ones were;
- `ceiling` writes its cached conversation on the first question of each case, cycle and answer
  schema and reads it on the rest, as the runner orders them.

Each request is priced on its own (`cost.cost_usd`), so a prompt past Haiku's 100,000-token tier
pays the higher rates. Any request whose prompt is over `LONG_PROMPT_TOKENS` is flagged. A memory
that hasn't been produced yet is counted at its full budget.
"""

import json
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from typing import Any, NamedTuple, Protocol, cast

import anthropic
from anthropic.types import MessageCountTokensToolParam, MessageParam, ToolParam
from compactbench.runner.reader import answer_schema

from backread_exp.arms import Arm, MemoryStore, prompt_for
from backread_exp.cost import (
    MEMORY_TOKENS,
    Assumptions,
    Estimate,
    Tokens,
    assumptions_for,
    estimate,
)
from backread_exp.dataset import Case
from backread_exp.model import Effort
from backread_exp.reader import QUESTION_ID, SEARCH_TOOL, SYSTEM, build_messages
from backread_exp.run import GridItem, question_for
from backread_exp.scoring import schema_key

CHARS_PER_TOKEN = 2.25
"""Characters per reader token for `CharCounter`. Measured with the token-counting endpoint on
Haiku 5.5: the first five cases' whole conversations at cycle 4 run 2.28 to 2.30 characters a
token, so this errs slightly high."""

LONG_PROMPT_TOKENS = 95_000
"""Prompts above this are flagged: close to Haiku 5.5's 100,000-token price tier."""

COUNT_THREADS = 4

PROBE_SCHEMA = {
    "type": "object",
    "properties": {QUESTION_ID: {"type": "string"}},
    "required": [QUESTION_ID],
    "additionalProperties": False,
}
"""The answer schema of a one-word answer, for checking the endpoint answers at all."""


class TokenCounter(Protocol):
    """Counts the prompt tokens of one request."""

    @property
    def name(self) -> str: ...

    def count(
        self,
        model: str,
        messages: Sequence[MessageParam],
        tools: Sequence[ToolParam],
        output_schema: Mapping[str, Any],
        effort: Effort,
    ) -> int: ...


class CharCounter:
    """Counts characters of the system text, message text, tools and schema, offline."""

    name = "characters"

    def count(
        self,
        model: str,
        messages: Sequence[MessageParam],
        tools: Sequence[ToolParam],
        output_schema: Mapping[str, Any],
        effort: Effort,
    ) -> int:
        chars = len(SYSTEM) + len(json.dumps(list(tools))) + len(json.dumps(dict(output_schema)))
        for message in messages:
            content = message["content"]
            if isinstance(content, str):
                chars += len(content)
            else:
                chars += sum(len(json.dumps(block, default=str)) for block in content)
        return math.ceil(chars / CHARS_PER_TOKEN)


class ApiCounter:
    """Counts with the API's token-counting endpoint, which is free. Asks once per request."""

    name = "token-counting endpoint"

    def __init__(self, client: anthropic.Anthropic) -> None:
        self._client = client
        self._counted: dict[str, int] = {}

    def count(
        self,
        model: str,
        messages: Sequence[MessageParam],
        tools: Sequence[ToolParam],
        output_schema: Mapping[str, Any],
        effort: Effort,
    ) -> int:
        key = json.dumps([model, list(messages), list(tools), dict(output_schema), effort])
        if key in self._counted:
            return self._counted[key]
        counted = self._client.messages.count_tokens(
            model=model,
            system=SYSTEM,
            messages=list(messages),
            tools=cast(list[MessageCountTokensToolParam], list(tools)) or anthropic.omit,
            thinking={"type": "adaptive"},
            output_config={
                "effort": effort,
                "format": {"type": "json_schema", "schema": dict(output_schema)},
            },
        )
        self._counted[key] = counted.input_tokens
        return counted.input_tokens


NO_CREDENTIALS = (
    "no Anthropic API credentials found; set an API key in the environment or run `ant auth login`"
)


def has_credentials(client: anthropic.Anthropic) -> bool:
    """Whether the SDK found credentials for `client`, checked without sending anything.

    The SDK finds credentials itself, from the environment or an `ant auth login` profile. When
    it finds none, building the client still works and the first request raises a bare
    `TypeError` ("Could not resolve authentication method"), so callers check this first. It
    mirrors the SDK's own check: an auth header from a key or token, or a credentials provider.
    """
    return bool(client.auth_headers) or client.credentials is not None


def best_counter(
    model: str,
    *,
    client: Callable[[], anthropic.Anthropic] = anthropic.Anthropic,
    say: Callable[[str], None] = print,
) -> TokenCounter:
    """`ApiCounter` if the API answers for `model` with the credentials found, else
    `CharCounter`."""
    try:
        made = client()
        if not has_credentials(made):
            say(
                "Token counting unavailable (no API credentials found); estimating from characters."
            )
            return CharCounter()
        counter = ApiCounter(made.with_options(max_retries=8))
        counter.count(model, [{"role": "user", "content": "hi"}], [], PROBE_SCHEMA, "low")
    except anthropic.AnthropicError as error:
        say(f"Token counting unavailable ({type(error).__name__}); estimating from characters.")
        return CharCounter()
    return counter


@dataclass(frozen=True, slots=True)
class LongPrompt:
    """A request whose prompt is over `LONG_PROMPT_TOKENS`."""

    arm: Arm
    case_id: str
    cycle: int
    tokens: float


@dataclass(frozen=True, slots=True)
class ArmEstimate:
    questions: int
    estimate: Estimate


@dataclass(frozen=True)
class RunEstimate:
    """Expected tokens and dollars for a run, per arm."""

    model: str
    """The model whose prices and tokenizer the estimate uses."""
    counter: str
    by_arm: dict[str, ArmEstimate]
    assumptions: str = ""
    """Where the reader's output and searches were measured (`Assumptions.source`)."""
    long_prompts: list[LongPrompt] = field(default_factory=list[LongPrompt])
    assumed_memories: int = 0
    """Case and cycle prompts counted with an assumed memory, because it wasn't produced yet."""

    @property
    def questions(self) -> int:
        return sum(arm.questions for arm in self.by_arm.values())

    @property
    def total(self) -> Estimate:
        return add_estimates(arm.estimate for arm in self.by_arm.values())

    def to_json(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "counter": self.counter,
            "assumptions": self.assumptions,
            "questions": self.questions,
            "total_usd": self.total.usd,
            "total": asdict(self.total),
            "by_arm": {
                arm: {"questions": a.questions, **asdict(a.estimate)}
                for arm, a in self.by_arm.items()
            },
            "long_prompts": [asdict(p) for p in self.long_prompts],
            "assumed_memories": self.assumed_memories,
        }


def add_estimates(estimates: Iterable[Estimate]) -> Estimate:
    parts = list(estimates)
    return Estimate(
        requests=sum(e.requests for e in parts),
        input=sum(e.input for e in parts),
        cache_write=sum(e.cache_write for e in parts),
        cache_read=sum(e.cache_read for e in parts),
        output=sum(e.output for e in parts),
        usd=sum(e.usd for e in parts),
    )


class _Count(NamedTuple):
    whole: int
    """The first request's prompt tokens."""
    cached: int
    """The part of `whole` under a cache marker."""
    memory_assumed: bool
    """Whether the memory wasn't produced yet, so its budget stood in for it."""


class _NoMemories:
    """Stands in for memories not produced yet: an empty context, counted at the budget later."""

    def memory(self, case_id: str, budget: int, cycle: int) -> str:
        return ""


def estimate_run(
    items: Sequence[GridItem],
    *,
    model: str,
    effort: Effort,
    cases: Mapping[str, Case],
    memories: MemoryStore,
    counter: TokenCounter,
    assumptions: Assumptions | None = None,
) -> RunEstimate:
    """Estimate answering `items` with `model`, priced at its rates. Output and searches come from
    `assumptions`, by default those measured for `model` at `effort`."""
    a = assumptions or assumptions_for(model, effort)
    groups: dict[tuple[Arm, str, int], list[GridItem]] = {}
    for item in items:
        groups.setdefault(item.group, []).append(item)

    def count(group: list[GridItem]) -> _Count:
        first = group[0]
        case, question = cases[first.case_id], question_for(cases, first)
        try:
            prompt = prompt_for(first.arm, case, first.cycle, memories)
            assumed = 0
        except FileNotFoundError:
            prompt = prompt_for(first.arm, case, first.cycle, _NoMemories())
            assumed = round(MEMORY_TOKENS[first.arm] * a.tokenizer_ratio)
        tools = [SEARCH_TOOL] if prompt.search is not None else []
        schema = answer_schema([(QUESTION_ID, question)])

        def tokens(context: str) -> int:
            messages = build_messages(replace(prompt, context=context), question)
            return counter.count(model, messages, tools, schema, effort)

        whole = tokens(prompt.context) + assumed
        cached = whole - tokens("") if prompt.cache_context else 0
        return _Count(whole, cached, bool(assumed))

    with ThreadPoolExecutor(COUNT_THREADS) as pool:
        counts = list(pool.map(count, groups.values()))

    by_arm: dict[str, list[Estimate]] = {}
    questions: dict[str, int] = {}
    long_prompts: list[LongPrompt] = []
    for (arm, case_id, cycle), group, counted in zip(groups, groups.values(), counts, strict=True):
        writes = len({schema_key(question_for(cases, item).format) for item in group})
        requests = _question_requests(arm, counted.whole, counted.cached, len(group), writes, a)
        by_arm.setdefault(arm, []).extend(estimate(model, [r], times=n) for r, n in requests)
        questions[arm] = questions.get(arm, 0) + len(group)
        longest = max(r.input + r.cache_write + r.cache_read for r, n in requests if n)
        if longest > LONG_PROMPT_TOKENS:
            long_prompts.append(LongPrompt(arm, case_id, cycle, longest))
    return RunEstimate(
        model=model,
        counter=counter.name,
        assumptions=a.source,
        by_arm={
            arm: ArmEstimate(questions[arm], add_estimates(parts)) for arm, parts in by_arm.items()
        },
        long_prompts=long_prompts,
        assumed_memories=sum(counted.memory_assumed for counted in counts),
    )


def _question_requests(
    arm: Arm, whole: int, cached: int, questions: int, writes: int, a: Assumptions
) -> list[tuple[Tokens, float]]:
    """Every request `questions` questions of one case and cycle are expected to send, each with
    how many times it is sent. The counts may be fractional: the search arms' questions are split
    by tool rounds in the measured shares.

    `whole` is the first request's prompt, `cached` the part of it under a cache marker, and
    `writes` how many answer schemas the questions use: each writes its own cached prefix.
    """
    output = a.output_per_request[arm]
    if cached:  # the first question writes the cache, the rest read it
        uncached = whole - cached
        first = Tokens(input=uncached, cache_write=cached, output=output)
        rest = Tokens(input=uncached, cache_read=cached, output=output)
        return [(first, writes), (rest, questions - writes)]
    return [
        (Tokens(input=whole + turn * (output + a.search_result), output=output), questions * share)
        for rounds, share in a.round_shares(arm)
        for turn in range(rounds + 1)
    ]


def format_estimate(title: str, run: RunEstimate) -> str:
    """The estimate as a table, one row per arm and a total."""
    header = ("arm", "questions", "requests", "input", "cache write", "cache read", "output", "usd")
    rows: list[tuple[str, ...]] = [header]
    for arm, a in [*run.by_arm.items(), ("total", ArmEstimate(run.questions, run.total))]:
        e = a.estimate
        tokens = (e.requests, e.input, e.cache_write, e.cache_read, e.output)
        rows.append((arm, f"{a.questions:,}", *(f"{round(n):,}" for n in tokens), f"${e.usd:.2f}"))
    widths = [max(len(row[i]) for row in rows) for i in range(len(header))]
    lines = [f"{title} ({run.model} prices, prompts counted by {run.counter})"]
    if run.assumptions:
        lines.append(f"Output and searches as measured in {run.assumptions}.")
    for row in rows:
        lines.append(
            "  ".join(
                cell.ljust(width) if i == 0 else cell.rjust(width)
                for i, (cell, width) in enumerate(zip(row, widths, strict=True))
            )
        )
    if run.long_prompts:
        lines.append(f"Prompts over {LONG_PROMPT_TOKENS:,} tokens:")
        lines += [
            f"  {p.arm} {p.case_id} cycle {p.cycle}: {round(p.tokens):,}" for p in run.long_prompts
        ]
    else:
        lines.append(f"No prompt over {LONG_PROMPT_TOKENS:,} tokens.")
    if run.assumed_memories:
        lines.append(
            f"{run.assumed_memories} prompts use memories not produced yet, counted at their "
            "full budget."
        )
    return "\n".join(lines)
