"""The estimator: per-arm tokens and dollars, caching, searches, long prompts and counters."""

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

import anthropic
import pytest
from anthropic.lib.credentials import AccessToken
from anthropic.types import MessageParam, ToolParam
from grid_fixtures import CASES, QUESTIONS_PER_CYCLE, Memories, NoMemories, case, entries

from backread_exp.arms import ARMS, SMALL_BUDGET
from backread_exp.cost import PILOT, Tokens, cost_usd
from backread_exp.estimate import (
    CHARS_PER_TOKEN,
    LONG_PROMPT_TOKENS,
    CharCounter,
    best_counter,
    estimate_run,
    format_estimate,
    has_credentials,
)
from backread_exp.model import Effort
from backread_exp.run import grid

MODEL = "claude-haiku-5-5"
GROUPS = len(CASES) * 2


class FixedCounter:
    """Every prompt is `base` tokens, plus `per_char` per character of its context message."""

    name = "fixed"

    def __init__(self, base: int = 1_000, per_char: float = 0) -> None:
        self.base = base
        self.per_char = per_char

    def count(
        self,
        model: str,
        messages: Sequence[MessageParam],
        tools: Sequence[ToolParam],
        output_schema: Mapping[str, Any],
        effort: Effort,
    ) -> int:
        content: Any = messages[0]["content"]
        fenced = content[0]["text"].split("<context>\n", 1)[1].split("\n</context>", 1)[0]
        context_chars = 0 if fenced == "(empty)" else len(fenced)
        return self.base + round(self.per_char * context_chars) + (100 if tools else 0)


def run_estimate(arms: Sequence[Any] = ARMS, counter: Any = None, **kwargs: Any) -> Any:
    return estimate_run(
        grid(kwargs.pop("entries", entries()), arms),
        model=MODEL,
        effort="high",
        cases=kwargs.pop("cases", CASES),
        memories=kwargs.pop("memories", Memories()),
        counter=counter or FixedCounter(),
        **kwargs,
    )


def test_every_arm_has_a_row_and_the_total_adds_up() -> None:
    estimate = run_estimate()
    assert list(estimate.by_arm) == list(ARMS)
    assert all(a.questions == GROUPS * QUESTIONS_PER_CYCLE for a in estimate.by_arm.values())
    assert estimate.total.usd == pytest.approx(
        sum(a.estimate.usd for a in estimate.by_arm.values())
    )
    assert estimate.to_json()["total_usd"] == estimate.total.usd


def test_an_arm_without_search_sends_one_request_per_question() -> None:
    a = PILOT
    summary = run_estimate(["summary"]).by_arm["summary"]
    questions = GROUPS * QUESTIONS_PER_CYCLE
    assert summary.estimate.requests == questions
    assert summary.estimate.input == 1_000 * questions
    assert summary.estimate.output == a.output_per_request["summary"] * questions
    one = Tokens(input=1_000, output=a.output_per_request["summary"])
    assert summary.estimate.usd == pytest.approx(cost_usd(MODEL, one) * questions)


def test_search_arms_resend_the_prompt_once_per_tool_round() -> None:
    a = replace(PILOT, tool_rounds={"search": {0: 1, 1: 1}, "search-nudged": {2: 3, 3: 1}})
    estimate = run_estimate(["search", "search-nudged"], assumptions=a)
    questions = GROUPS * QUESTIONS_PER_CYCLE
    assert estimate.by_arm["search"].estimate.requests == pytest.approx(questions * 1.5)
    nudged = estimate.by_arm["search-nudged"].estimate
    assert nudged.requests == pytest.approx(questions * 3.25)
    output = a.output_per_request["search-nudged"]

    def loop(rounds: int) -> float:
        return sum(1_100 + turn * (output + a.search_result) for turn in range(rounds + 1))

    assert nudged.input == pytest.approx((0.75 * loop(2) + 0.25 * loop(3)) * questions)
    assert nudged.output == pytest.approx(output * 3.25 * questions)


def test_the_estimate_uses_the_assumptions_measured_for_the_model_and_effort() -> None:
    estimate = run_estimate(["summary"])
    assert estimate.assumptions == PILOT.source
    assert f"measured in {PILOT.source}" in format_estimate("t", estimate)
    assert estimate.to_json()["assumptions"] == PILOT.source


def test_ceiling_writes_once_per_answer_schema_and_reads_after() -> None:
    # Each case and cycle asks two string questions and one list question: two cached prefixes.
    ceiling = run_estimate(["ceiling"], FixedCounter(per_char=0.25)).by_arm["ceiling"].estimate
    assert ceiling.cache_write > 0
    assert ceiling.cache_read == pytest.approx(ceiling.cache_write / 2)
    assert ceiling.input == 1_000 * GROUPS * QUESTIONS_PER_CYCLE


def test_a_long_prompt_is_flagged_and_priced_at_the_higher_tier() -> None:
    cases = {c.case_id: c for c in (case("case-a", filler=500_000), case("case-b"))}
    estimate = run_estimate(
        ["ceiling"], FixedCounter(per_char=0.25), cases=cases, entries=entries(cases)
    )
    flagged = {(p.case_id, p.cycle) for p in estimate.long_prompts}
    assert flagged == {("case-a", 0), ("case-a", 1)}
    assert all(p.tokens > LONG_PROMPT_TOKENS for p in estimate.long_prompts)
    assert f"Prompts over {LONG_PROMPT_TOKENS:,} tokens" in format_estimate("t", estimate)


def test_missing_memories_are_counted_at_their_budget() -> None:
    a = PILOT
    estimate = run_estimate(["summary", "floor"], memories=NoMemories())
    assert estimate.assumed_memories == GROUPS
    per_question = 1_000 + round(SMALL_BUDGET * a.tokenizer_ratio)
    assert estimate.by_arm["summary"].estimate.input == per_question * GROUPS * QUESTIONS_PER_CYCLE
    assert "not produced yet" in format_estimate("t", estimate)


def test_the_table_has_each_arm_tokens_dollars_and_a_total() -> None:
    text = format_estimate("Estimate", run_estimate(counter=CharCounter()))
    lines = text.splitlines()
    assert "characters" in lines[0]
    assert lines[1] == f"Output and searches as measured in {PILOT.source}."
    assert lines[2].split() == [
        "arm",
        "questions",
        "requests",
        "input",
        "cache",
        "write",
        "cache",
        "read",
        "output",
        "usd",
    ]
    rows = {line.split()[0]: line for line in lines[3:]}
    assert set(ARMS) | {"total"} <= set(rows)
    assert all("$" in rows[arm] for arm in [*ARMS, "total"])


def test_char_counter_divides_characters_by_the_measured_ratio() -> None:
    extra = round(CHARS_PER_TOKEN * 1_000)
    short = CharCounter().count(MODEL, [{"role": "user", "content": "x"}], [], {}, "high")
    long = CharCounter().count(MODEL, [{"role": "user", "content": "x" * extra}], [], {}, "high")
    assert long - short == pytest.approx(1_000, abs=1)


def test_best_counter_falls_back_to_characters_when_the_api_errors() -> None:
    said: list[str] = []

    def no_client() -> anthropic.Anthropic:
        raise anthropic.AnthropicError("no credentials")

    assert isinstance(best_counter(MODEL, client=no_client, say=said.append), CharCounter)
    assert "characters" in said[0]


@pytest.mark.usefixtures("no_credentials")
def test_best_counter_falls_back_to_characters_when_the_sdk_finds_no_credentials() -> None:
    """The real SDK raises a `TypeError`, not an `AnthropicError`, when it finds no credentials."""
    said: list[str] = []
    assert isinstance(best_counter(MODEL, say=said.append), CharCounter)
    assert said == [
        "Token counting unavailable (no API credentials found); estimating from characters."
    ]


def test_best_counter_does_not_hide_other_type_errors() -> None:
    def broken() -> anthropic.Anthropic:
        raise TypeError("unexpected keyword argument")

    with pytest.raises(TypeError, match="unexpected keyword"):
        best_counter(MODEL, client=broken, say=print)


@pytest.mark.usefixtures("no_credentials")
def test_has_credentials_sees_what_the_sdk_found() -> None:
    assert not has_credentials(anthropic.Anthropic())
    assert has_credentials(anthropic.Anthropic(auth_token="a token"))

    def provider(*, force_refresh: bool = False) -> AccessToken:
        return AccessToken("a token")

    assert has_credentials(anthropic.Anthropic(credentials=provider))
