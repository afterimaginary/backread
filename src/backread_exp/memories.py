"""The `memories` command: produces and saves the compacted memories every arm reads.

    uv run python -m backread_exp memories --cases 3 --budget 1024 --estimate
    uv run python -m backread_exp memories --cases 3 --budget 1024 --max-usd 0.10

It takes the first `--cases` cases in case order, runs `sectioned-summary` over each case's cycles
at one budget (`backread_exp.compact`) and writes each memory to
`data/memories/<budget>/<case id>/<cycle>.json` as soon as it is made, with its `cl100k_base` token
count, the compactor's usage and the compactor's artifact. Memories already on disk are skipped,
so a rerun is a no-op and an interrupted run picks up where it stopped: a case resumes at its
first missing cycle, from the saved artifact of the cycle before.

`--estimate` prints the projected tokens and dollars for the memories still to make and calls
nothing. A paid run prints the same estimate first, then makes every call through a
`cost.GuardedProvider`, so each one is capped by `--max-usd` and the project cap and logged in the
ledger.
"""

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Callable, Sequence
from contextlib import aclosing
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TextIO

from compactbench.contracts import CompactionArtifact
from compactbench.providers import Provider
from compactbench.rendering import render_turns
from compactbench.tokens import count_tokens

from backread_exp.arms import MemoryFiles
from backread_exp.compact import (
    BUDGETS,
    COMPACTOR_MODEL,
    CompactorAnthropicProvider,
    Memory,
    produce_memories,
)
from backread_exp.cost import (
    REPO_ROOT,
    Estimate,
    GuardedProvider,
    RunStoppedError,
    SpendError,
    SpendGuard,
    Tokens,
    add_max_usd_argument,
    estimate,
)
from backread_exp.dataset import Case, compactbench_turns, load_practice
from backread_exp.sample import ordered_cases

COMPACT_OVERHEAD_TOKENS = 200
"""The compactor's prompt beyond the turns and the previous summary, in `cl100k_base` tokens.
The allowance CompactBench's own estimator makes."""

COMPACTOR_TOKENIZER_RATIO = 1.53
"""Haiku input tokens billed per `cl100k_base` token of the projected compactor prompt (turns,
previous summary at its full budget, `COMPACT_OVERHEAD_TOKENS`). Measured over the pilot's 30
calls (`data/memories/`): 1.42 to 1.56 per call, 1.53 over all their tokens. Higher than the
reader's `Assumptions.tokenizer_ratio`, since it also absorbs the compactor's real prompt text."""

MEASURED_OUTPUT_TOKENS = {1024: 4_159, 4096: 10_356}
"""Mean output tokens per compactor call at each budget, thinking included, over the pilot's 15
calls per budget (`data/memories/`). Haiku writes past the budget and thinks first, so this is 3
and 2.5 times the budget."""

DEFAULT_CONCURRENCY = 4
"""Cases compacted at once. A case's cycles always run in order."""


@dataclass(frozen=True, slots=True)
class Todo:
    """What is left to make for one case: its cycles from `start` on."""

    case: Case
    start: int
    previous: CompactionArtifact | None
    """The saved artifact of the cycle before `start`; `None` when starting at cycle 0."""
    remade: tuple[int, ...] = ()
    """Cycles after `start` already saved, which are made again and overwritten."""

    @property
    def cycles(self) -> int:
        return len(self.case.cycles) - self.start


def todo(case: Case, budget: int, files: MemoryFiles) -> Todo | None:
    """What is left of `case` at `budget`, or `None` when every cycle is saved.

    The chain resumes at the first missing cycle. Any later cycle already saved is made again,
    since it was compacted from a chain that no longer holds.
    """
    saved = [files.path(case.case_id, budget, cycle.index).exists() for cycle in case.cycles]
    if all(saved):
        return None
    start = saved.index(False)
    remade = tuple(
        cycle.index for cycle, done in zip(case.cycles[start:], saved[start:], strict=True) if done
    )
    if start == 0:
        return Todo(case, 0, None, remade)
    before = files.path(case.case_id, budget, case.cycles[start - 1].index)
    return Todo(case, start, load_artifact(before), remade)


def save_memory(memory: Memory, files: MemoryFiles) -> Path:
    """Write `memory` as JSON, whole or not at all."""
    path = files.path(memory.case_id, memory.budget, memory.cycle)
    record = {
        "case_id": memory.case_id,
        "cycle": memory.cycle,
        "budget": memory.budget,
        "model": COMPACTOR_MODEL,
        "text": memory.text,
        "tokens": memory.tokens,
        "usage": asdict(memory.usage),
        "artifact": memory.artifact.model_dump(mode="json", by_alias=True),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".json.partial")
    partial.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(partial, path)
    return path


def load_artifact(path: Path) -> CompactionArtifact:
    """The compactor artifact saved with a memory."""
    record = json.loads(path.read_text(encoding="utf-8"))
    return CompactionArtifact.model_validate(record["artifact"])


def projected_prompt_tokens(case: Case, position: int, budget: int) -> int:
    """CompactBench's projection of the compactor prompt for `case`'s cycle at `position`, in
    `cl100k_base` tokens: the cycle's new turns, the previous summary at its full budget after
    cycle 0, and the prompt's fixed text."""
    turns = render_turns(compactbench_turns(case.cycles[position].turns))
    summary = budget if position > 0 else 0
    return count_tokens(turns) + summary + COMPACT_OVERHEAD_TOKENS


def estimate_memories(todos: Sequence[Todo], budget: int) -> Estimate:
    """Projected tokens and dollars for the compactor calls `todos` need, one per cycle.

    Input is CompactBench's own projection (`projected_prompt_tokens`), converted to Haiku's
    tokens with `COMPACTOR_TOKENIZER_RATIO`. Output is the pilot's measured mean per call
    at `budget` (`MEASURED_OUTPUT_TOKENS`), not CompactBench's assumption that a call writes the
    budget, since Haiku writes past it and its thinking is billed as output too.
    """
    output = MEASURED_OUTPUT_TOKENS[budget]
    requests: list[Tokens] = []
    for item in todos:
        for position in range(item.start, len(item.case.cycles)):
            prompt = projected_prompt_tokens(item.case, position, budget)
            requests.append(Tokens(input=prompt * COMPACTOR_TOKENIZER_RATIO, output=output))
    return estimate(COMPACTOR_MODEL, requests)


async def produce(
    todos: Sequence[Todo],
    *,
    budget: int,
    provider: Provider,
    files: MemoryFiles,
    concurrency: int = DEFAULT_CONCURRENCY,
    on_saved: Callable[[Memory], None] = lambda memory: None,
    on_error: Callable[[], None] = lambda: None,
) -> int:
    """Make and save every memory `todos` need; return how many were saved.

    Up to `concurrency` cases run at once. After the first error no new call starts, but calls
    already in flight finish and their memories are saved, since they may have been billed. Then
    the first error is raised, a `SpendError` before any other. `on_error` runs at the first
    error; a paid run stops its guard there, so calls waiting for room don't start. A call that
    fails after it may have been billed has already stopped the guard itself.
    """
    limit = asyncio.Semaphore(concurrency)
    saved = 0
    stopped = False

    async def one(item: Todo) -> None:
        nonlocal saved, stopped
        async with limit:
            if stopped:
                return
            memories = produce_memories(
                item.case,
                budget=budget,
                provider=provider,
                start=item.start,
                previous=item.previous,
            )
            try:
                async with aclosing(memories):
                    async for memory in memories:
                        save_memory(memory, files)
                        saved += 1
                        on_saved(memory)
                        if stopped:
                            return
            except Exception:
                if not stopped:
                    stopped = True
                    on_error()
                raise

    results = await asyncio.gather(*(one(item) for item in todos), return_exceptions=True)
    errors = [result for result in results if isinstance(result, BaseException)]
    if errors:
        # Calls refused because the run stopped only follow the error that stopped it.
        errors = [e for e in errors if not isinstance(e, RunStoppedError)] or errors
        raise next((e for e in errors if isinstance(e, SpendError)), errors[0])
    return saved


# The command.


def add_parser(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:  # pyright: ignore[reportPrivateUsage]
    parser = commands.add_parser(
        "memories",
        help="produce the compacted memories the arms read",
        description="Run sectioned-summary over the first N cases in case order and save each "
        "memory under data/memories/. Memories already saved are skipped. The run is named "
        "memories-<budget>-<N>-cases, and --max-usd caps everything spent under that name, "
        "earlier attempts at the same run included.",
    )
    parser.add_argument(
        "--cases", type=_positive_int, required=True, help="how many cases, in case order"
    )
    parser.add_argument(
        "--budget", type=int, choices=BUDGETS, required=True, help="memory budget in tokens"
    )
    parser.add_argument(
        "--estimate",
        action="store_true",
        help="print the projected tokens and dollars and call nothing",
    )
    add_max_usd_argument(parser, required=False)
    parser.add_argument(
        "--concurrency",
        type=_positive_int,
        default=DEFAULT_CONCURRENCY,
        help=f"cases compacted at once (default {DEFAULT_CONCURRENCY})",
    )
    parser.set_defaults(command=command)


def command(
    args: argparse.Namespace,
    *,
    provider_factory: Callable[[], Provider] = CompactorAnthropicProvider,
    repo: Path = REPO_ROOT,
    files: MemoryFiles | None = None,
    out: TextIO = sys.stdout,
) -> int:
    """Run `memories` with parsed `args`; return the exit status.

    `provider_factory` builds the provider each paid call goes to, inside the guard.
    """
    files = files or MemoryFiles()
    budget: int = args.budget
    cases = select_cases(args.cases)
    todos = [item for case in cases if (item := todo(case, budget, files)) is not None]
    projected = estimate_memories(todos, budget)
    print_estimate(out, cases=len(cases), todos=todos, budget=budget, projected=projected)
    if args.estimate or not todos:
        return 0
    if args.max_usd is None:
        print("memories: a paid run needs --max-usd", file=sys.stderr)
        return 2
    run_id = f"memories-{budget}-{len(cases)}-cases"

    def report(memory: Memory) -> None:
        print(
            f"  {memory.case_id} cycle {memory.cycle}: {memory.tokens:,} tokens "
            f"(used {memory.usage.input:,} in, {memory.usage.output:,} out)",
            file=out,
        )

    try:
        with SpendGuard(run_id, max_usd=args.max_usd, repo=repo) as guard:
            provider = GuardedProvider(provider_factory(), guard)
            try:
                saved = asyncio.run(
                    produce(
                        todos,
                        budget=budget,
                        provider=provider,
                        files=files,
                        concurrency=args.concurrency,
                        on_saved=report,
                        on_error=lambda: guard.stop("an earlier call in this run failed"),
                    )
                )
            finally:
                print(
                    f"Run {run_id!r} has spent ${guard.run_spent:.4f}; "
                    f"project total ${guard.project_spent:.4f}.",
                    file=out,
                )
    except SpendError as error:
        print(f"memories: stopped: {error}", file=sys.stderr)
        return 1
    print(f"Saved {saved} memories.", file=out)
    return 0


def select_cases(count: int) -> list[Case]:
    """The first `count` cases in case order."""
    cases = ordered_cases(load_practice())
    if count > len(cases):
        raise SystemExit(f"memories: --cases {count}, but the suite has {len(cases)} cases")
    return cases[:count]


def print_estimate(
    out: TextIO, *, cases: int, todos: Sequence[Todo], budget: int, projected: Estimate
) -> None:
    print(
        f"Memories: sectioned-summary on {COMPACTOR_MODEL}, budget {budget:,} tokens\n"
        f"  cases: {cases} ({len(todos)} with memories to make)   "
        f"compactor calls: {sum(item.cycles for item in todos)}\n"
        f"  estimate: {projected.input:,.0f} input tokens, {projected.output:,.0f} output tokens, "
        f"${projected.usd:.4f}",
        file=out,
    )
    for item in todos:
        if item.remade:
            cycles = ", ".join(str(cycle) for cycle in item.remade)
            print(
                f"  {item.case.case_id}: cycle {item.case.cycles[item.start].index} is missing, so "
                f"saved cycles {cycles} are made again",
                file=out,
            )


def _positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, not {value}")
    return value
