"""The experiment's command line: `uv run python -m backread_exp <command>`.

Commands:

- `memories`: produce the compacted memories the arms read (`backread_exp.memories`).
- `run`: run a grid of arms and questions (`backread_exp.grid`).
- `estimate`: estimate a run, or the core grid (`backread_exp.grid`).
- `report`: the tables, charts and gallery from saved runs (`backread_exp.report`).
- `find-traces`: the traces that fit a gallery pattern (`backread_exp.gallery`).
- `offline`: every step on a few cases with fake models (`backread_exp.offline`).
"""

import argparse
from collections.abc import Sequence

from backread_exp import gallery, grid, memories, offline, report


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        prog="backread-exp", description="Run the backread experiment from a source checkout."
    )
    commands = root.add_subparsers(title="commands", required=True)
    memories.add_parser(commands)
    grid.add_parsers(commands)
    report.add_parser(commands)
    gallery.add_parser(commands)
    offline.add_parser(commands)
    return root


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    return args.command(args)
