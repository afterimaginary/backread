"""Finding the saved runs a report reads, by run id prefix: `main-*`, `summary-rerun-*` and
`second-model-*`, and the extra `third-model-*` (see `backread_exp.report`)."""

from dataclasses import dataclass
from pathlib import Path

from backread_exp.run import RUN_INFO, RunError
from backread_exp.trace import read_traces


@dataclass(frozen=True)
class Runs:
    """The run directories that make up each run the report reads."""

    main: tuple[Path, ...]
    summary_rerun: tuple[Path, ...]
    second_model: tuple[Path, ...]
    third_model: tuple[Path, ...] = ()


def find_runs(runs_dir: Path) -> Runs:
    """The runs in `runs_dir` with at least one trace, by run id prefix. A run refused or stopped
    before its first answer has none and is left out. Refuses if there is no main run."""

    def named(prefix: str) -> tuple[Path, ...]:
        found = (path.parent for path in runs_dir.glob(f"{prefix}*/{RUN_INFO}") if path.is_file())
        return tuple(sorted(run for run in found if next(read_traces(run), None) is not None))

    runs = Runs(
        named("main-"), named("summary-rerun-"), named("second-model-"), named("third-model-")
    )
    if not runs.main:
        raise RunError(f"no main run (a main-* run directory) in {runs_dir}")
    return runs
