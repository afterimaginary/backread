"""The `offline` command: the whole pipeline on a few cases with fake models, no key, no cost.

    uv run python -m backread_exp offline                 # 2 cases, under data/cache/offline/
    uv run python -m backread_exp offline --cases 3 --out /tmp/offline

It runs the steps a real run takes, in order, each through the same code:

1. **Memories** for the first `--cases` cases at both budgets (`backread_exp.memories`), with
   CompactBench's `MockProvider` in place of the compactor model, saved under `<out>/memories/`.
2. **Runs** against `AnsweringFake` (`backread_exp.grid`), reading those memories, under
   `<out>/runs/`: the main run (`main-fake`, every arm), the second `summary` run
   (`summary-rerun-fake`) and the second-model run (`second-model-fake`, its four arms on the
   second-model question set). Each prints its estimate first, priced as the main model, as
   every fake run is.
3. **Report** (`backread_exp.report`): `summary.json`, `tables.md` and `charts/` under `<out>`.

Nothing is written to `results/` or `data/memories/`, and no ledger entry is made. Rerunning picks
up where the last run stopped, as each step does on its own; the report is always rewritten. The
numbers mean nothing (the fake answers every question the same way); the run checks that every
step fits the next. `make report REPORT_RUNS=data/cache/offline/runs REPORT_OUT=data/cache/offline`
regenerates the report from its traces.
"""

import argparse
import asyncio
import sys
from pathlib import Path

from compactbench.providers.mock import MockProvider

from backread_exp import grid, report
from backread_exp.arms import ARMS, Arm, MemoryFiles
from backread_exp.compact import BUDGETS
from backread_exp.memories import produce, select_cases, todo
from backread_exp.run import PILOT_CASES, REPO_ROOT, RunError
from backread_exp.sample import QuestionSet

OUT_DIR = REPO_ROOT / "data" / "cache" / "offline"
"""Ignored by git, beside the fake runs, so the offline run never mixes with real results."""

DEFAULT_CASES = 2

FAKE_MEMORY = (
    "1. Primary request and intent\n"
    "- (offline fake memory: written by a mock compactor, not a model)"
)
"""What the mock compactor returns for every cycle."""

RUNS: tuple[tuple[tuple[Arm, ...], QuestionSet, str], ...] = (
    (ARMS, "main", "main-fake"),
    (("summary",), "main", "summary-rerun-fake"),
    (grid.SECOND_MODEL_ARMS, "second-model", "second-model-fake"),
)
"""Each offline run's arms, question set and run id, named as `report` finds them."""


def add_parser(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:  # pyright: ignore[reportPrivateUsage]
    parser = commands.add_parser(
        "offline",
        help="run memories, the runs, the analysis and the charts with fake models",
        description="Run every step of the experiment on the first N cases with fake models: "
        "no API key, no network beyond the dataset's first load, no cost.",
    )
    parser.add_argument(
        "--cases",
        type=grid.positive,
        default=DEFAULT_CASES,
        help=f"the first N cases, at most {PILOT_CASES} (default {DEFAULT_CASES})",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=OUT_DIR,
        help=f"where everything goes (default {OUT_DIR.relative_to(REPO_ROOT)})",
    )
    parser.set_defaults(command=command)


def command(args: argparse.Namespace) -> int:
    cases: int = args.cases
    out: Path = args.out
    if cases > PILOT_CASES:
        print(f"offline: at most {PILOT_CASES} cases, not {cases}", file=sys.stderr)
        return 2
    memories = make_memories(cases, MemoryFiles(out / "memories"))
    print(f"Memories: {memories} made under {out / 'memories'}.")
    try:
        for arms, question_set, run_id in RUNS:
            grid.run_command(run_args(arms, question_set, run_id, cases, out))
        written = report.report(out / "runs", out)
    except RunError as error:
        print(f"offline: error: {error}", file=sys.stderr)
        return 1
    print(f"Report: {len(written)} files under {out}.")
    return 0


def make_memories(cases: int, files: MemoryFiles) -> int:
    """Save every memory the first `cases` cases still need at both budgets; return how many."""
    made = 0
    for budget in BUDGETS:
        todos = [item for case in select_cases(cases) if (item := todo(case, budget, files))]
        provider = MockProvider(default=FAKE_MEMORY)
        made += asyncio.run(produce(todos, budget=budget, provider=provider, files=files))
    return made


def run_args(
    arms: tuple[Arm, ...], question_set: QuestionSet, run_id: str, cases: int, out: Path
) -> argparse.Namespace:
    """One offline run's arguments, parsed by the real `run` parser so they stay in step with it.

    `--max-usd` is required there but a fake run spends nothing and opens no spend guard.
    """
    root = argparse.ArgumentParser()
    grid.add_parsers(root.add_subparsers())
    return root.parse_args(
        [
            *("run", "--model", grid.FAKE, "--arms", *arms, "--cases", str(cases)),
            *("--max-usd", "1", "--set", question_set, "--run-id", run_id),
            *("--runs-dir", str(out / "runs"), "--memories", str(out / "memories")),
        ]
    )
