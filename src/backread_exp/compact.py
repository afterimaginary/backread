"""Produces one fixed compacted memory per case and cycle.

Every memory comes from CompactBench's built-in `sectioned-summary` compactor at its default
settings. The compactor class is called directly with a provider, the same way CompactBench's
runner calls it, so the reader CompactBench's runner would also pay for never runs. A test checks
that the memories match the text the runner itself shows its reader. See docs/compaction-notes.md.

The compactor makes one model call per cycle, so a case costs 5 calls per budget.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from compactbench.compactors.sectioned_summary import SectionedSummaryCompactor
from compactbench.contracts import CompactionArtifact, CompactionRequest
from compactbench.contracts import Turn as CompactBenchTurn
from compactbench.providers import Provider
from compactbench.rendering import render_artifact
from compactbench.tokens import count_tokens, head_tokens

from backread_exp.dataset import Case, Turn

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
    prompt_tokens: int
    completion_tokens: int
    """Usage reported by the provider for this cycle's compaction call."""


async def produce_memories(
    case: Case, *, budget: int, provider: Provider, model: str = COMPACTOR_MODEL
) -> list[Memory]:
    """Compact every cycle of `case` in order and return one memory per cycle.

    Each cycle's request holds the previous cycle's artifact and only the turns since, as in
    CompactBench's runner. The memory is the rendered artifact, cut to `budget` tokens if the
    compactor overran it, which is the text the runner's reader would see.
    """
    compactor = SectionedSummaryCompactor(provider, model)
    previous: CompactionArtifact | None = None
    memories: list[Memory] = []
    for cycle in case.cycles:
        request = CompactionRequest(
            cycle=cycle.index,
            turns=_compactbench_turns(cycle.turns),
            previous_artifact=previous,
            token_budget=budget,
        )
        artifact = await compactor.compact(request)
        text = head_tokens(render_artifact(artifact), budget)
        metadata = artifact.method_metadata
        memories.append(
            Memory(
                case_id=case.case_id,
                cycle=cycle.index,
                budget=budget,
                text=text,
                tokens=count_tokens(text),
                prompt_tokens=int(metadata.get("prompt_tokens", 0)),
                completion_tokens=int(metadata.get("completion_tokens", 0)),
            )
        )
        previous = artifact
    await compactor.aclose()
    return memories


def _compactbench_turns(turns: Sequence[Turn]) -> list[CompactBenchTurn]:
    """Our tag-free turns as CompactBench turns, which then carry empty `tags` as in its runner."""
    return [
        CompactBenchTurn(id=turn.id, role=turn.role, content=turn.content, name=turn.name)
        for turn in turns
    ]
