"""The `report` command: the tables and charts, regenerated from saved runs.

    uv run python -m backread_exp report                       # results/runs/ into results/
    uv run python -m backread_exp report --runs data/cache/offline/runs --out data/cache/offline

It finds the runs in `--runs` by run id, analyses them (`backread_exp.analyze`) into
`summary.json` and `tables.md`, then draws the charts from that summary (`backread_exp.charts`)
into `charts/`, all under `--out`. If `--out` holds `gallery-picks.json`, it also renders
`gallery.md` from the main run (`backread_exp.gallery`). Last it rewrites the generated blocks in
`REPORT.md` (`backread_exp.document`): by default only when `--runs` and `--out` are the defaults,
so reporting other runs never touches the report; `--document` names the file to rewrite. Run
ids say which run is which, and a run directory with no traces yet (a refused or interrupted
start) is skipped:

- `main-*`: the main run, all six arms on the main question set. Several directories (a reused
  pilot plus the rest, say) are read as one run. Required.
- `summary-rerun-*`: the second `summary` run, for the flip rate. Optional.
- `second-model-*`: the second-model run. Optional.
- `third-model-*`: the third-model run, an extra added after the plan. Optional.

`main-<model>` and `second-model-<model>` are the ids `run` gives by default; the second `summary`
run needs `--run-id summary-rerun-<model>`. Nothing here touches the network.
"""

import argparse
import sys
from pathlib import Path

from backread_exp import analyze, charts, document, gallery
from backread_exp.cost import COMMITTED_LEDGER, Ledger, LedgerError
from backread_exp.run import REPO_ROOT, RunError
from backread_exp.runs import find_runs

RUNS_DIR = REPO_ROOT / "results" / "runs"
OUT_DIR = REPO_ROOT / "results"
DOCUMENT = REPO_ROOT / "REPORT.md"
LEDGER = REPO_ROOT / COMMITTED_LEDGER


def report(
    runs_dir: Path, out_dir: Path, report_md: Path | None = None, ledger: Path = LEDGER
) -> list[Path]:
    """Analyse the runs in `runs_dir`, draw the charts and, if given, rewrite `report_md`'s
    generated blocks, its spend from `ledger`; return every file written."""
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
        load(runs.third_model) if runs.third_model else None,
    )
    written = analyze.write(summary, out_dir) + charts.render(summary, out_dir / "charts")
    picks = out_dir / gallery.PICKS
    gallery_md = None
    if picks.exists():
        chosen, main_run = gallery.read_picks(picks), gallery.load_main(runs.main)
        path = out_dir / gallery.GALLERY
        path.write_text(gallery.render(chosen, main_run, out_dir), encoding="utf-8")
        written.append(path)
        if report_md is not None:  # the same gallery, linked from the document's directory
            gallery_md = gallery.render(chosen, main_run, report_md.parent)
    if report_md is None:
        return written
    try:
        entries = Ledger(ledger).entries()
    except LedgerError as error:
        raise RunError(str(error)) from error
    sources = document.Sources(
        summary=summary,
        charts_dir=out_dir / "charts",
        gallery=gallery_md,
        ledger=entries,
        base=report_md.parent,
    )
    return written + document.update(report_md, sources)


def add_parser(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:  # pyright: ignore[reportPrivateUsage]
    parser = commands.add_parser(
        "report",
        help="regenerate the tables, charts and gallery from saved runs",
        description="Analyse the main-*, summary-rerun-*, second-model-* and third-model-* runs "
        "in --runs and write summary.json, tables.md and charts/ under --out, and gallery.md if "
        "--out holds gallery-picks.json; then rewrite REPORT.md's generated blocks.",
    )
    parser.add_argument(
        "--runs", type=Path, default=RUNS_DIR, help="the run directories' parent (results/runs)"
    )
    parser.add_argument("--out", type=Path, default=OUT_DIR, help="where to write (results)")
    parser.add_argument(
        "--document",
        type=Path,
        help="the Markdown file whose generated blocks to rewrite (REPORT.md when --runs and "
        "--out are the defaults, else none)",
    )
    parser.set_defaults(command=command)


def command(args: argparse.Namespace) -> int:
    try:
        report_md: Path | None = args.document
        defaults = (args.runs.resolve(), args.out.resolve()) == (
            RUNS_DIR.resolve(),
            OUT_DIR.resolve(),
        )
        if report_md is None and defaults:
            report_md = DOCUMENT
        written = report(args.runs, args.out, report_md)
    except RunError as error:
        print(f"report: error: {error}", file=sys.stderr)
        return 1
    print(f"Wrote {len(written)} files under {args.out}.")
    return 0
