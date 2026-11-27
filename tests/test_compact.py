"""Memories come out one per cycle, within budget, and match what CompactBench's runner shows.

Integration tests: loading a case needs tiktoken's `cl100k_base` file, so these run under
`make verify`. Every model call goes to CompactBench's `MockProvider`; nothing is paid for.
"""

import asyncio

import pytest
from compactbench.compactors.sectioned_summary import SectionedSummaryCompactor
from compactbench.contracts import CompactionArtifact
from compactbench.providers import CountingProvider
from compactbench.providers.mock import MockProvider
from compactbench.runner.cycle import execute_cycle
from compactbench.scenarios import expand_suite, get_suite

from backread_exp.compact import BUDGETS, COMPACTOR_MODEL, Memory, produce_memories
from backread_exp.dataset import SUITE, Case, load_practice

pytestmark = pytest.mark.integration


def collect(case: Case, budget: int, provider: MockProvider) -> list[Memory]:
    async def every_memory() -> list[Memory]:
        return [m async for m in produce_memories(case, budget=budget, provider=provider)]

    return asyncio.run(every_memory())


def stub_summaries(facts: int = 2000) -> list[str]:
    """One canned summary per cycle. The default length is well over the larger budget."""
    return ["\n".join(f"- cycle {c} fact {n}" for n in range(facts)) for c in range(5)]


@pytest.mark.parametrize("budget", BUDGETS)
def test_one_memory_per_cycle_within_budget(budget: int) -> None:
    case = load_practice()[0]
    provider = MockProvider(responses=stub_summaries())

    memories = collect(case, budget, provider)

    assert [m.cycle for m in memories] == [0, 1, 2, 3, 4]
    assert len(provider.calls) == 5
    assert all(call.model == COMPACTOR_MODEL for call in provider.calls)
    assert all(0 < m.tokens <= budget for m in memories)
    # Each memory carries its own cycle's compactor call and nothing else.
    assert all(m.calls == 1 for m in memories)
    assert [m.usage.input for m in memories] == [
        max(1, len(call.prompt) // 4) for call in provider.calls
    ]
    assert all(f"cycle {m.cycle} fact 0" in m.text for m in memories)
    # Later requests never carry the earlier turns.
    first_turn = case.cycles[0].turns[0].content
    assert first_turn in provider.calls[0].prompt
    assert all(first_turn not in call.prompt for call in provider.calls[1:])


@pytest.mark.parametrize("budget", BUDGETS)
@pytest.mark.parametrize("facts", [2000, 20], ids=["trimmed", "fits"])
def test_matches_compactbench_runner(budget: int, facts: int) -> None:
    """Same compactor prompts and the same memory text as CompactBench's own cycle runner."""
    case = load_practice()[0]
    ours = MockProvider(responses=stub_summaries(facts))
    memories = collect(case, budget, ours)

    generated = expand_suite(get_suite(SUITE))[0]
    assert generated.case_id == case.case_id
    theirs = MockProvider(responses=stub_summaries(facts))
    compactor_provider = CountingProvider(theirs)
    compactor = SectionedSummaryCompactor(compactor_provider, COMPACTOR_MODEL)

    async def run_cycles() -> list[str]:
        previous: CompactionArtifact | None = None
        visible: list[str] = []
        for cycle in range(len(generated.cycles)):
            execution = await execute_cycle(
                case=generated,
                cycle=cycle,
                previous_artifact=previous,
                compactor=compactor,
                compactor_provider=compactor_provider,
                reader=CountingProvider(MockProvider(default="{}")),
                reader_model=COMPACTOR_MODEL,
                budget_tokens=budget,
            )
            previous = execution.artifact
            visible.append(execution.visible_context)
        return visible

    visible = asyncio.run(run_cycles())

    assert [call.prompt for call in ours.calls] == [call.prompt for call in theirs.calls]
    assert [m.text for m in memories] == visible
    assert all((m.tokens < budget - 8) == (facts == 20) for m in memories)
