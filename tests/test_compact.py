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

from backread_exp.compact import BUDGETS, COMPACTOR_MODEL, produce_memories
from backread_exp.dataset import SUITE, load_practice

pytestmark = pytest.mark.integration


def stub_summaries() -> list[str]:
    """One canned summary per cycle, each well over the larger budget."""
    return ["\n".join(f"- cycle {c} fact {n}" for n in range(2000)) for c in range(5)]


@pytest.mark.parametrize("budget", BUDGETS)
def test_one_memory_per_cycle_within_budget(budget: int) -> None:
    case = load_practice()[0]
    provider = MockProvider(responses=stub_summaries())

    memories = asyncio.run(produce_memories(case, budget=budget, provider=provider))

    assert [m.cycle for m in memories] == [0, 1, 2, 3, 4]
    assert len(provider.calls) == 5
    assert all(call.model == COMPACTOR_MODEL for call in provider.calls)
    assert all(0 < m.tokens <= budget for m in memories)
    assert all(f"cycle {m.cycle} fact 0" in m.text for m in memories)
    # Each later request carries the previous memory, never the earlier turns.
    assert "PREVIOUSLY COMPACTED CONTEXT" not in provider.calls[0].prompt
    for call, previous in zip(provider.calls[1:], memories, strict=False):
        assert previous.text.removeprefix("SUMMARY:\n") in call.prompt
    first_turn = case.cycles[0].turns[0].content
    assert first_turn in provider.calls[0].prompt
    assert all(first_turn not in call.prompt for call in provider.calls[1:])


def test_matches_compactbench_runner() -> None:
    """Same compactor prompts and the same memory text as CompactBench's own cycle runner."""
    budget = BUDGETS[0]
    case = load_practice()[0]
    ours = MockProvider(responses=stub_summaries())
    memories = asyncio.run(produce_memories(case, budget=budget, provider=ours))

    generated = expand_suite(get_suite(SUITE))[0]
    assert generated.case_id == case.case_id
    theirs = MockProvider(responses=stub_summaries())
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
