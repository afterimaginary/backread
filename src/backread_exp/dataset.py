"""Loads the CompactBench `practice` suite as typed cases, cycles, turns and questions.

CompactBench builds its suites with its own loader, `expand_suite`, which is pure: the same
package version always gives the same cases, generated locally from seeds. The generator sizes
each conversation with the `cl100k_base` tokenizer, so the first load downloads tiktoken's
tokenizer file (hash-checked, cached under `TIKTOKEN_CACHE_DIR` or the temp directory); every
load after that is offline.
The suite version is checked at load so a CompactBench upgrade that changes the suite fails
loudly instead of silently changing the experiment.

Turn `tags` are generation metadata: they mark which turns hold an answer and which are filler.
They are dropped here, and `Turn` has no field for them, so nothing downstream can index them
or show them to a model.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache

from compactbench.contracts import GeneratedCase, Probe
from compactbench.contracts import Turn as CompactBenchTurn
from compactbench.contracts.case import TurnRole
from compactbench.scenarios import expand_suite, get_suite

SUITE = "practice"
SUITE_VERSION = "2.0.1"

type Question = Probe
"""One question asked after a cycle is compacted: CompactBench's own probe, unchanged."""


@dataclass(frozen=True, slots=True)
class Turn:
    """One message of the conversation. Has no `tags`, and `slots` means none can be added."""

    id: int
    role: TurnRole
    content: str
    name: str | None
    """Tool name, for tool turns only."""


@dataclass(frozen=True, slots=True)
class Cycle:
    """The turns compacted at one cycle, and the questions asked afterwards."""

    index: int
    turns: tuple[Turn, ...]
    questions: tuple[Question, ...]


@dataclass(frozen=True, slots=True)
class Case:
    """One long synthetic conversation, split into cycles."""

    case_id: str
    seed: int
    cycles: tuple[Cycle, ...]

    def turns_through(self, cycle: int) -> tuple[Turn, ...]:
        """Every turn from cycle 0 up to and including `cycle`: the original conversation."""
        if not 0 <= cycle < len(self.cycles):
            raise IndexError(
                f"case {self.case_id} has cycles 0 to {len(self.cycles) - 1}, not {cycle}"
            )
        return tuple(turn for spec in self.cycles[: cycle + 1] for turn in spec.turns)


@cache
def load_practice() -> tuple[Case, ...]:
    """All 48 cases of `practice@2.0.1`, in CompactBench's own order."""
    suite = get_suite(SUITE)
    if suite.version != SUITE_VERSION:
        raise RuntimeError(
            f"installed compactbench has {suite.label}, but the experiment is pinned to "
            f"{SUITE}@{SUITE_VERSION}"
        )
    return tuple(_case(generated) for generated in expand_suite(suite))


def _case(generated: GeneratedCase) -> Case:
    return Case(
        case_id=generated.case_id,
        seed=generated.seed,
        cycles=tuple(
            Cycle(
                index=spec.cycle,
                turns=tuple(
                    Turn(id=turn.id, role=turn.role, content=turn.content, name=turn.name)
                    for turn in spec.turns
                ),
                questions=tuple(spec.probes),
            )
            for spec in generated.cycles
        ),
    )


def compactbench_turns(turns: Sequence[Turn]) -> list[CompactBenchTurn]:
    """Our tag-free turns as CompactBench turns, which then carry empty `tags` as in its runner.

    CompactBench's compactor and its `render_turn` take its own turn type.
    """
    return [
        CompactBenchTurn(id=turn.id, role=turn.role, content=turn.content, name=turn.name)
        for turn in turns
    ]
