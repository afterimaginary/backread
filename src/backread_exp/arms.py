"""The six arms: what each reader sees for one case and cycle.

An arm decides only three things, as PLAN.md's Arms table freezes them: the context text, whether
the reader gets the search tool, and whether the nudge sentence comes before the question.
Everything else in the request is the reader's (`backread_exp.reader`), and the same for every
arm. `prompt_for` turns an arm, a case and a cycle into the reader's `Prompt`.

| Arm | Context text | Search tool | Nudge |
| --- | --- | --- | --- |
| `floor` | nothing | no | no |
| `summary` | the 1,024-token memory | no | no |
| `summary-big` | the 4,096-token memory | no | no |
| `search` | the 1,024-token memory | yes | no |
| `search-nudged` | the 1,024-token memory | yes | yes |
| `ceiling` | the whole conversation so far, cached | no | no |

The conversation so far, for `ceiling` and the search index, is every turn from cycle 0 up to
and including the current cycle, without `tags`, each rendered with CompactBench's `render_turn`.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol, get_args

from compactbench.rendering import render_turn, render_turns

from backread.search import Index
from backread_exp.compact import BUDGETS
from backread_exp.dataset import Case, compactbench_turns
from backread_exp.reader import Prompt

type Arm = Literal["floor", "summary", "summary-big", "search", "search-nudged", "ceiling"]
ARMS: tuple[Arm, ...] = get_args(Arm.__value__)

SMALL_BUDGET, BIG_BUDGET = BUDGETS
"""The memory budgets, in tokens: 1,024 for `summary` and both search arms, 4,096 for
`summary-big`."""

NUDGE = (
    "The summary in <context> may be out of date: check exact values, owners, dates and rules"
    " with the search tool before answering."
)

MEMORY_DIR = Path("data/memories")


class MemoryStore(Protocol):
    """Where the arms get each case's compacted memories."""

    def memory(self, case_id: str, budget: int, cycle: int) -> str:
        """The memory text the reader sees after `cycle` is compacted at `budget` tokens."""
        ...


@dataclass(frozen=True)
class MemoryFiles:
    """Memories saved as `<root>/<budget>/<case id>/<cycle>.json`, each with the text under
    `text`, as the memory producer writes them."""

    root: Path = MEMORY_DIR

    def path(self, case_id: str, budget: int, cycle: int) -> Path:
        return self.root / str(budget) / case_id / f"{cycle}.json"

    def memory(self, case_id: str, budget: int, cycle: int) -> str:
        path = self.path(case_id, budget, cycle)
        if not path.exists():
            raise FileNotFoundError(f"no memory at {path}: produce the memories first")
        text = json.loads(path.read_text(encoding="utf-8"))["text"]
        if not isinstance(text, str):
            raise ValueError(f"{path} holds no memory text")
        return text


def prompt_for(arm: Arm, case: Case, cycle: int, memories: MemoryStore) -> Prompt:
    """What `arm` shows the reader for every question asked after `cycle` of `case`.

    One prompt serves every question of that case and cycle, so a search arm builds its index
    once per case and cycle.
    """
    match arm:
        case "floor":
            return Prompt(context="")
        case "summary":
            return Prompt(context=memories.memory(case.case_id, SMALL_BUDGET, cycle))
        case "summary-big":
            return Prompt(context=memories.memory(case.case_id, BIG_BUDGET, cycle))
        case "search":
            return Prompt(
                context=memories.memory(case.case_id, SMALL_BUDGET, cycle),
                search=Index(conversation_records(case, cycle)),
            )
        case "search-nudged":
            return Prompt(
                context=memories.memory(case.case_id, SMALL_BUDGET, cycle),
                search=Index(conversation_records(case, cycle)),
                nudge=NUDGE,
            )
        case "ceiling":
            return Prompt(context=conversation_text(case, cycle), cache_context=True)


def conversation_text(case: Case, cycle: int) -> str:
    """The whole conversation so far as one text: CompactBench's `render_turns`."""
    return render_turns(compactbench_turns(case.turns_through(cycle)))


def conversation_records(case: Case, cycle: int) -> list[tuple[str, str]]:
    """The conversation so far as search records: one per turn, `(turn id, render_turn)`."""
    return [
        (str(turn.id), render_turn(turn)) for turn in compactbench_turns(case.turns_through(cycle))
    ]
