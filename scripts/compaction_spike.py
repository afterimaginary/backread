"""Produces the five memories of one case at both budgets with a stub provider. No model calls.

    uv run python scripts/compaction_spike.py [case index, default 0]

The stub stands in for `claude-haiku-5-5` and returns a long canned summary per cycle, longer
than either budget, so the output shows the call count, the budget trimming and the size of each
memory. It shows the path works, not what a real summary holds.
"""

import asyncio
import sys

from compactbench.providers.mock import MockProvider

from backread_exp.compact import BUDGETS, produce_memories
from backread_exp.dataset import load_practice


def stub_summaries(cycles: int) -> list[str]:
    return [
        "\n".join(f"- Stub fact {n} from cycle {cycle}." for n in range(800))
        for cycle in range(cycles)
    ]


async def main(case_index: int) -> None:
    case = load_practice()[case_index]
    print(f"case {case.case_id}, {len(case.cycles)} cycles")
    for budget in BUDGETS:
        provider = MockProvider(responses=stub_summaries(len(case.cycles)))
        memories = [m async for m in produce_memories(case, budget=budget, provider=provider)]
        print(f"\nbudget {budget:,}: {len(provider.calls)} compactor calls")
        for memory in memories:
            first = memory.text.splitlines()[1]
            print(f"  cycle {memory.cycle}: {memory.tokens:,} tokens, starts {first!r}")


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 0))
