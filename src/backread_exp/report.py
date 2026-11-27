"""The `report` command: the tables and charts, regenerated from saved runs.

    uv run python -m backread_exp report                       # results/runs/ into results/
    uv run python -m backread_exp report --runs data/cache/offline/runs --out data/cache/offline

It finds the runs in `--runs` by run id, analyses them (`backread_exp.analyze`) into
`summary.json` and `tables.md`, then draws the charts from that summary (`backread_exp.charts`)
into `charts/`, all under `--out`. If `--out` holds `gallery-picks.json`, it also renders
`gallery.md` from the main run (`backread_exp.gallery`). Run ids say which run is which, and a run
directory with no traces yet (a refused or interrupted start) is skipped:

- `main-*`: the main run, all six arms on the main question set. Several directories (a reused
  pilot plus the rest, say) are read as one run. Required.
- `summary-rerun-*`: the second `summary` run, for the flip rate. Optional.
- `second-model-*`: the second-model run. Optional.

`main-<model>` and `second-model-<model>` are the ids `run` gives by default; the second `summary`
run needs `--run-id summary-rerun-<model>`. Nothing here touches the network.
"""

import argparse
import sys
from pathlib import Path

from backread_exp import analyze, charts, gallery
from backread_exp.run import REPO_ROOT, RunError
from backread_exp.runs import find_runs

RUNS_DIR = REPO_ROOT / "results" / "runs"
OUT_DIR = REPO_ROOT / "results"


def report(runs_dir: Path, out_dir: Path) -> list[Path]:
    """Analyse the runs in `runs_dir` and draw the charts; return every file written."""
    runs = find_runs(runs_dir)
    order = analyze.manifest_case_order()

    def load(run_dirs: tuple[Path, ...]) -> analyze.Run:
        try:
            return analyze.load_run(run_dirs, order)
        except ValueError as error:  # traces that can't be one run, such as two reader models
            names = ", ".join(run.name for run in run_dirs)
            raise RunError(f"{names}: {error}") from error

    summary = analyze.summarize(
        load(runs.main),
        load(runs.summary_rerun) if runs.summary_rerun else None,
        load(runs.second_model) if runs.second_model else None,
    )
    written = analyze.write(summary, out_dir) + charts.render(summary, out_dir / "charts")
    return written + gallery.write_gallery(runs.main, out_dir)


def add_parser(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:  # pyright: ignore[reportPrivateUsage]
    parser = commands.add_parser(
        "report",
        help="regenerate the tables, charts and gallery from saved runs",
        description="Analyse the main-*, summary-rerun-* and second-model-* runs in --runs and "
        "write summary.json, tables.md and charts/ under --out, and gallery.md if --out holds "
        "gallery-picks.json.",
    )
    parser.add_argument(
        "--runs", type=Path, default=RUNS_DIR, help="the run directories' parent (results/runs)"
    )
    parser.add_argument("--out", type=Path, default=OUT_DIR, help="where to write (results)")
    parser.set_defaults(command=command)


def command(args: argparse.Namespace) -> int:
    try:
        written = report(args.runs, args.out)
    except RunError as error:
        print(f"report: error: {error}", file=sys.stderr)
        return 1
    print(f"Wrote {len(written)} files under {args.out}.")
    return 0
