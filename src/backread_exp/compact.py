"""Produces one fixed compacted memory per case and cycle.

Every memory comes from CompactBench's built-in `sectioned-summary` compactor at its default
settings. The compactor class is called directly with a provider, the same way CompactBench's
runner calls it, so the reader CompactBench's runner would also pay for never runs. A test checks
that the memories match the text the runner itself shows its reader. See docs/compaction-notes.md.

The compactor makes one model call per cycle, so a case costs 5 calls per budget.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import ClassVar

import anthropic
from compactbench.compactors.sectioned_summary import SectionedSummaryCompactor
from compactbench.contracts import CompactionArtifact, CompactionRequest
from compactbench.providers import (
    AnthropicProvider,
    CompletionRequest,
    CompletionResponse,
    Provider,
)
from compactbench.rendering import render_artifact
from compactbench.tokens import count_tokens, head_tokens

from backread_exp.dataset import Case, compactbench_turns
from backread_exp.model import Usage

COMPACTOR_MODEL = "claude-haiku-5-5"
BUDGETS = (1024, 4096)
"""Token budgets for a memory, in `cl100k_base` tokens of its rendered text."""


@dataclass(frozen=True, slots=True)
class Memory:
    """What replaces the conversation after one cycle is compacted."""

    case_id: str
    cycle: int
    budget: int
    text: str
    """The memory exactly as CompactBench's reader would see it."""
    tokens: int
    """`cl100k_base` tokens in `text`; never more than `budget`."""
    usage: Usage
    """What the compactor's model calls for this cycle used, summed."""
    calls: int
    """The compactor's model calls for this cycle: 1 for `sectioned-summary`."""
    artifact: CompactionArtifact
    """The compactor's own output, which the next cycle's request carries."""


async def produce_memories(
    case: Case,
    *,
    budget: int,
    provider: Provider,
    start: int = 0,
    previous: CompactionArtifact | None = None,
) -> AsyncIterator[Memory]:
    """Compact the cycles of `case` in order, from `start`, and yield one memory per cycle.

    Each cycle's request holds the previous cycle's artifact and only the turns since, as in
    CompactBench's runner. The memory is the rendered artifact, cut to `budget` tokens if the
    compactor overran it, which is the text the runner's reader would see. To pick up a chain
    part way, pass the cycle to start at and the artifact of the cycle before it.
    """
    if (start == 0) != (previous is None):
        raise ValueError("pass the previous cycle's artifact exactly when starting after cycle 0")
    recorder = UsageRecorder(provider)
    compactor = SectionedSummaryCompactor(recorder, COMPACTOR_MODEL)
    try:
        for cycle in case.cycles[start:]:
            request = CompactionRequest(
                cycle=cycle.index,
                turns=compactbench_turns(cycle.turns),
                previous_artifact=previous,
                token_budget=budget,
            )
            artifact = await compactor.compact(request)
            text = head_tokens(render_artifact(artifact), budget)
            usages = recorder.take()
            yield Memory(
                case_id=case.case_id,
                cycle=cycle.index,
                budget=budget,
                text=text,
                tokens=count_tokens(text),
                usage=sum_usage(usages),
                calls=len(usages),
                artifact=artifact,
            )
            previous = artifact
    finally:
        await compactor.aclose()


def response_usage(response: CompletionResponse) -> Usage:
    """A CompactBench response's usage, split the way it is priced.

    CompactBench's Anthropic provider reports the uncached input as `prompt_tokens` and the cache
    counts in `raw`.
    """
    return Usage(
        input=response.prompt_tokens,
        cache_write=int(response.raw.get("cache_creation_input_tokens") or 0),
        cache_read=int(response.raw.get("cache_read_input_tokens") or 0),
        output=response.completion_tokens,
    )


def sum_usage(usages: list[Usage]) -> Usage:
    return Usage(
        input=sum(u.input for u in usages),
        cache_write=sum(u.cache_write for u in usages),
        cache_read=sum(u.cache_read for u in usages),
        output=sum(u.output for u in usages),
    )


class UsageRecorder(Provider):
    """Passes requests to `inner` and keeps each response's usage until `take` is called."""

    key: ClassVar[str] = "usage-recorder"

    def __init__(self, inner: Provider) -> None:
        self.inner = inner
        self._usages: list[Usage] = []

    @property
    def endpoint_kind(self) -> str:
        return self.inner.endpoint_kind

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        response = await self.inner.complete(request)
        self._usages.append(response_usage(response))
        return response

    def take(self) -> list[Usage]:
        """The usages recorded since the last call, which are then forgotten."""
        usages, self._usages = self._usages, []
        return usages


class CompactorAnthropicProvider(AnthropicProvider):
    """CompactBench's Anthropic provider with its request handling but the SDK's credentials.

    CompactBench's own `__init__` reads its key only from its own environment variable, so it is
    replaced: a bare `AsyncAnthropic` resolves credentials itself (the SDK's key variable or an
    `ant auth login` profile). Retries are set the way `cost.GuardedProvider` requires, so every
    request that may have been billed gets its own guarded call: the SDK client retries nothing,
    and CompactBench retries only 429s. Relies on the provider's private attributes, which the
    exact CompactBench pin keeps stable.
    """

    def __init__(self) -> None:  # pyright: ignore[reportMissingSuperCall]
        self._client = anthropic.AsyncAnthropic(max_retries=0)
        self._max_retries = 1
        self._base_backoff_seconds = 2.0
