"""The `run` and `estimate` commands: run a grid of arms and questions, or estimate one.

    uv run python -m backread_exp run --arms floor summary ceiling --cases 3 \\
        --model claude-haiku-5-5 --max-usd 2
    uv run python -m backread_exp estimate            # the core grid, as `make estimate` prints

A paid `run`, and `estimate --counter api`, refuse to start when the SDK finds no Anthropic API
credentials. `run` prints its estimate before the first request and refuses to start without
`--max-usd`, which caps the run's spend over every attempt in its run directory: ledger spend
under the same run id from before the directory was created, by a run since moved aside, isn't
counted. A paid run also refuses to start while any memory it needs is missing. `--model fake`
runs offline against `AnsweringFake`, priced as Haiku so its dollars can be read against an
estimate, with placeholder text for any memory not produced yet; it makes no paid call, writes no
ledger, and keeps its runs under the ignored `data/cache/fake-runs/` unless `--runs-dir` says
otherwise.

Each start saves the whole run's estimate as `estimate.json`. A start of at most
`gates.PILOT_CASES` cases also saves it as `pilot-estimate.json`, which the pilot's cost gate
reads, so a full run that resumes the pilot's run directory leaves the pilot's estimate alone.
"""

import argparse
import json
import sys
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import get_args

import anthropic

from backread_exp.arms import ARMS, MEMORY_DIR, Arm, MemoryFiles, MemoryStore
from backread_exp.compact import BUDGETS
from backread_exp.cost import (
    GuardedModel,
    SpendError,
    SpendGuard,
    add_max_usd_argument,
    cost_usd,
)
from backread_exp.dataset import Case, load_practice
from backread_exp.estimate import (
    ApiCounter,
    CharCounter,
    RunEstimate,
    TokenCounter,
    add_estimates,
    best_counter,
    estimate_run,
    format_estimate,
    has_credentials,
)
from backread_exp.gates import PILOT_CASES, harness_hash, save_pilot_estimate
from backread_exp.memories import estimate_memories
from backread_exp.memories import todo as memory_todo
from backread_exp.model import AnsweringFake, AnthropicModel, Effort, Model
from backread_exp.reader import Price
from backread_exp.run import (
    GATES_FILE,
    REPO_ROOT,
    RUN_INFO,
    RUNS_DIR,
    GridItem,
    Progress,
    RunError,
    RunInfo,
    check_size,
    current_commit,
    execute,
    grid,
    open_run,
    write_estimate,
)
from backread_exp.sample import QuestionSet, ordered_cases, read_manifest, select
from backread_exp.trace import QuestionId, TraceWriter, read_traces

MAIN_MODEL = "claude-haiku-5-5"
SECOND_MODEL = "claude-sonnet-5-5"
THIRD_MODEL = "claude-opus-5-5"
"""An extra reader added after the plan: the second-model run's arms and question set again, on a
stronger model. It decides no hypothesis and is not part of the core grid."""
FAKE = "fake"
FAKE_PRICED_AS = MAIN_MODEL

DEFAULT_EFFORT: dict[str, Effort] = {
    MAIN_MODEL: "high",
    SECOND_MODEL: "high",
    THIRD_MODEL: "high",
    FAKE: "high",
}
"""Both runs at `high`. PLAN.md's Reader table had the second model at `medium`; it moved to `high`
after the pilot, as recorded in PLAN.md's Deviations."""

SECOND_MODEL_ARMS: tuple[Arm, ...] = ("summary", "summary-big", "search", "search-nudged")
ALL_CASES = 48
DEFAULT_CONCURRENCY = 8
PROGRESS_EVERY = 100
FAKE_RUNS_DIR = REPO_ROOT / "data" / "cache" / "fake-runs"
"""Where fake runs go by default: ignored by git, so they never mix with real results."""

type Say = Callable[[str], None]


def add_parsers(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:  # pyright: ignore[reportPrivateUsage]
    run = commands.add_parser(
        "run",
        help="run a grid of arms and questions",
        description="Ask the manifest's questions for the first N cases in each arm. Prints the "
        "estimate first. Rerunning the same run id resumes it.",
    )
    run.add_argument("--arms", nargs="+", choices=ARMS, required=True)
    run.add_argument("--cases", type=positive, required=True, help="the first N cases")
    run.add_argument(
        "--model", required=True, help=f"{MAIN_MODEL}, {SECOND_MODEL}, {THIRD_MODEL} or {FAKE}"
    )
    add_max_usd_argument(run)
    add_run_shape_arguments(run)
    run.add_argument("--run-id", help="defaults to <set>-<model>; reuse one to resume")
    run.add_argument("--concurrency", type=positive, default=DEFAULT_CONCURRENCY)
    run.add_argument("--runs-dir", type=Path, help=f"defaults to {RUNS_DIR.relative_to(REPO_ROOT)}")
    run.add_argument("--gates", type=Path, default=GATES_FILE, help="the pilot-gates file")
    run.add_argument(
        "--memories",
        type=Path,
        default=MEMORY_DIR,
        help=f"the saved memories (default {MEMORY_DIR})",
    )
    run.set_defaults(command=_reporting_errors("run", run_command))

    estimate = commands.add_parser(
        "estimate", help="estimate one run, or with no --model the core grid"
    )
    estimate.add_argument("--model", help="estimate one run of this model instead")
    estimate.add_argument("--arms", nargs="+", choices=ARMS, help="with --model; default all")
    estimate.add_argument("--cases", type=positive, default=ALL_CASES)
    estimate.add_argument(
        "--second-cases",
        type=positive,
        help="cases in the core grid's second-model run (default --cases)",
    )
    estimate.add_argument(
        "--runs-dir",
        type=Path,
        default=RUNS_DIR,
        help="saved runs whose questions the core grid doesn't project again",
    )
    add_run_shape_arguments(estimate)
    estimate.add_argument(
        "--counter",
        choices=("auto", "api", "chars"),
        default="auto",
        help="auto uses the token-counting endpoint if credentials work, else characters",
    )
    estimate.set_defaults(command=_reporting_errors("estimate", estimate_command))


def _reporting_errors(
    name: str, command: Callable[[argparse.Namespace], None]
) -> Callable[[argparse.Namespace], int]:
    """The command, returning 1 with the message for a refusal or a spend error."""

    def run(args: argparse.Namespace) -> int:
        try:
            command(args)
        except (RunError, SpendError) as error:
            print(f"{name}: error: {error}", file=sys.stderr)
            return 1
        return 0

    return run


def add_run_shape_arguments(command: argparse.ArgumentParser) -> None:
    command.add_argument("--effort", choices=get_args(Effort), help="defaults to PLAN.md's")
    command.add_argument("--set", dest="question_set", choices=get_args(QuestionSet.__value__))


def positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, not {value}")
    return value


@dataclass(frozen=True)
class RunSpec:
    """One run of the grid: which model, at what effort, on which questions and arms."""

    model: str
    effort: Effort
    question_set: QuestionSet
    arms: tuple[Arm, ...]
    cases: int


def spec_for(
    model: str,
    arms: Sequence[Arm],
    cases: int,
    effort: Effort | None = None,
    question_set: QuestionSet | None = None,
) -> RunSpec:
    """A run of `model`, at PLAN.md's effort and question set unless told otherwise."""
    if cases > ALL_CASES:
        raise RunError(f"there are {ALL_CASES} cases, not {cases}")
    effort = effort or DEFAULT_EFFORT.get(model)
    if effort is None:
        raise RunError(f"no default effort for {model!r}; pass --effort")
    default_set: QuestionSet = "second-model" if model in (SECOND_MODEL, THIRD_MODEL) else "main"
    return RunSpec(model, effort, question_set or default_set, tuple(arms), cases)


NO_CREDENTIALS = (
    "no Anthropic API credentials found; set an API key in the environment or run `ant auth login`"
)


def require_credentials() -> None:
    """Refuse a paid command before it does any work if the SDK finds no credentials, rather
    than let the first request die with the SDK's bare `TypeError`."""
    with anthropic.Anthropic() as client:
        if not has_credentials(client):
            raise RunError(NO_CREDENTIALS)


def run_command(args: argparse.Namespace, *, say: Say = print) -> None:
    spec = spec_for(args.model, args.arms, args.cases, args.effort, args.question_set)
    fake = spec.model == FAKE
    if not fake:
        require_credentials()
    harness = harness_hash()
    check_size(spec.cases, args.gates, harness)  # before loading anything
    run_id: str = args.run_id or f"{spec.question_set}-{spec.model}"
    run_dir: Path = (args.runs_dir or (FAKE_RUNS_DIR if fake else RUNS_DIR)) / run_id
    items = grid(select(read_manifest(), spec.question_set, spec.cases), spec.arms)
    cases = practice_cases()
    memories: MemoryStore = (
        PlaceholderMemories(args.memories) if fake else MemoryFiles(args.memories)
    )
    info = RunInfo(
        run_id=run_id,
        model=spec.model,
        effort=spec.effort,
        question_set=spec.question_set,
        harness_hash=harness,
        commit=current_commit(),
        created_at=datetime.now(UTC).isoformat(timespec="seconds"),
    )
    with open_run(run_dir, info) as saved, TraceWriter(run_dir) as writer:
        todo = [item for item in items if not writer.is_done(item.question_id)]
        say(f"Run {run_id} in {run_dir}: {len(items) - len(todo)} of {len(items)} questions done.")
        if not todo:
            return
        priced_as = FAKE_PRICED_AS if fake else spec.model
        counter = CharCounter() if fake else best_counter(priced_as, say=say)

        def estimate(questions: Sequence[GridItem]) -> RunEstimate:
            return estimate_run(
                questions,
                model=priced_as,
                effort=spec.effort,
                cases=cases,
                memories=memories,
                counter=counter,
            )

        whole = estimate(items)
        say(format_estimate(f"Estimate for the whole run, {len(items):,} questions", whole))
        write_estimate(run_dir, whole.to_json())
        if spec.cases <= PILOT_CASES:  # kept for the cost gate once a full run resumes this run
            save_pilot_estimate(run_dir, whole.to_json())
        left = estimate(todo) if len(todo) < len(items) else whole
        if left is not whole:
            say(f"Still to run: {len(todo):,} questions, about ${left.total.usd:.2f}.")
        if whole.assumed_memories and not fake:
            raise RunError(
                f"{whole.assumed_memories} prompts need memories that haven't been produced; "
                "produce them before a paid run"
            )

        def report(progress: Progress) -> None:
            if progress.answered % PROGRESS_EVERY == 0 or progress.answered == progress.to_answer:
                say(f"  {progress.answered:,}/{progress.to_answer:,} answered, ${progress.usd:.4f}")

        def run_with(
            model: Model, price: Price, on_error: Callable[[], None] = lambda: None
        ) -> None:
            traces = execute(
                todo,
                run_id=run_id,
                model=model,
                effort=spec.effort,
                cases=cases,
                memories=memories,
                writer=writer,
                price=price,
                concurrency=args.concurrency,
                progress=report,
                on_error=on_error,
            )
            say(f"Done: {len(traces):,} questions, ${sum(t.usd for t in traces):.4f}.")

        if fake:
            run_with(AnsweringFake(FAKE), lambda _, usage: cost_usd(priced_as, usage))
            return
        with SpendGuard(run_id, max_usd=args.max_usd, since=saved.created_at) as guard:
            say(
                f"Spent so far: ${guard.run_spent:.4f} on this run, ${guard.project_spent:.4f} "
                f"in the project. Run cap ${args.max_usd:.2f}."
            )
            if guard.earlier_spent:
                say(
                    f"Not counted against the cap: ${guard.earlier_spent:.4f} under {run_id!r} "
                    f"from before {run_dir} was created, by an earlier run."
                )
            room = args.max_usd - guard.run_spent
            if left.total.usd > room:
                say(
                    f"Warning: the estimate (${left.total.usd:.2f}) is above the ${room:.2f} left "
                    "under --max-usd, so the run will likely stop partway."
                )
            run_with(
                GuardedModel(AnthropicModel(spec.model), guard),
                cost_usd,
                lambda: guard.stop("an earlier question in this run failed"),
            )


class PlaceholderMemories(MemoryFiles):
    """Saved memories where they exist, else a placeholder, so fake runs need none produced."""

    def memory(self, case_id: str, budget: int, cycle: int) -> str:
        try:
            return super().memory(case_id, budget, cycle)
        except FileNotFoundError:
            return f"(placeholder memory: {case_id}, cycle {cycle}, {budget} tokens)"


def estimate_command(args: argparse.Namespace, *, say: Say = print) -> None:
    if args.model is None:
        given = [
            flag
            for flag, value in (
                ("--arms", args.arms),
                ("--effort", args.effort),
                ("--set", args.question_set),
            )
            if value is not None
        ]
        if given:
            raise RunError(f"{', '.join(given)} need --model; the core grid fixes them")
    if args.counter == "api":
        require_credentials()
    cases = practice_cases()
    manifest = read_manifest()
    memories = MemoryFiles()
    counters: dict[str, TokenCounter] = {}

    def counter_for(model: str) -> TokenCounter:
        if model not in counters:
            if args.counter == "chars":
                counters[model] = CharCounter()
            elif args.counter == "api":
                counters[model] = ApiCounter(anthropic.Anthropic().with_options(max_retries=8))
            else:
                counters[model] = best_counter(model, say=say)
        return counters[model]

    def estimate(spec: RunSpec, done: Collection[QuestionId] = ()) -> RunEstimate:
        items = grid(select(manifest, spec.question_set, spec.cases), spec.arms)
        items = [item for item in items if item.question_id not in done]
        return estimate_run(
            items,
            model=spec.model,
            effort=spec.effort,
            cases=cases,
            memories=memories,
            counter=counter_for(spec.model),
        )

    if args.model is not None:
        if args.second_cases is not None:
            raise RunError("--second-cases is for the core grid; drop --model")
        spec = spec_for(args.model, args.arms or ARMS, args.cases, args.effort, args.question_set)
        title = f"{spec.model} at {spec.effort}, {spec.question_set} set, {spec.cases} cases"
        say(format_estimate(title, estimate(spec)))
        return

    # The core grid, as PLAN.md's sizing rule counts it: the main run, its second `summary`
    # run (the same requests again), the second-model run, and the memories still to make for
    # both budgets (both runs read the same ones). Questions already traced in a saved run of the
    # same model, effort, question set and harness count toward it (PLAN.md: the pilot's traces
    # count toward the main run), so they aren't projected again.
    second_cases = args.second_cases or args.cases
    main_spec = spec_for(MAIN_MODEL, ARMS, args.cases)
    second_spec = spec_for(SECOND_MODEL, SECOND_MODEL_ARMS, second_cases)
    harness = harness_hash()
    main_done = traced(main_spec, args.runs_dir, harness, say)
    second_done = traced(second_spec, args.runs_dir, harness, say)
    main_run = estimate(main_spec, main_done)
    repeat = estimate(replace(main_spec, arms=("summary",)))
    second = estimate(second_spec, second_done)
    for title, run in (
        (f"Main run: {main_spec.cases} cases, {main_spec.effort}", main_run),
        ("Second summary run (the main run's summary requests again, every case)", repeat),
        (f"Second-model run: {second_spec.cases} cases, {second_spec.effort}", second),
    ):
        say(format_estimate(title, run))
        say("")
    ordered = ordered_cases(cases.values())[: max(args.cases, second_cases)]
    memory_estimates = [
        estimate_memories(
            [item for case in ordered if (item := memory_todo(case, budget, memories))], budget
        )
        for budget in BUDGETS
    ]
    for budget, projected in zip(BUDGETS, memory_estimates, strict=True):
        say(f"Memories at {budget:,} tokens still to make: ${projected.usd:.2f}")
    total = add_estimates([main_run.total, repeat.total, second.total, *memory_estimates])
    say(f"Core grid total: {total.requests:,.0f} requests, ${total.usd:.2f}.")


def traced(spec: RunSpec, runs_dir: Path, harness: str, say: Say = print) -> set[QuestionId]:
    """The questions already traced in `spec`'s saved run, `<set>-<model>` under `runs_dir`,
    if it was made with the same model, effort, question set and harness; else none."""
    run_dir = runs_dir / f"{spec.question_set}-{spec.model}"
    if not (run_dir / RUN_INFO).exists():
        return set()
    info = json.loads((run_dir / RUN_INFO).read_text(encoding="utf-8"))
    wanted = {
        "model": spec.model,
        "effort": spec.effort,
        "question_set": spec.question_set,
        "harness_hash": harness,
    }
    differ = [name for name, value in wanted.items() if info.get(name) != value]
    if differ:
        say(f"{run_dir.name}: made with a different {', '.join(differ)}; projecting all of it.")
        return set()
    done = {trace.question_id for trace in read_traces(run_dir)}
    say(f"{run_dir.name}: {len(done):,} questions already traced, not projected again.")
    return done


def practice_cases() -> dict[str, Case]:
    return {case.case_id: case for case in load_practice()}
