"""The experiment's command line: `uv run python -m backread_exp <command>`.

Commands:

- `memories`: produce the compacted memories the arms read (`backread_exp.memories`).
"""

import argparse
from collections.abc import Sequence

from backread_exp import memories


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        prog="backread-exp", description="Run the backread experiment from a source checkout."
    )
    commands = root.add_subparsers(title="commands", required=True)
    memories.add_parser(commands)
    return root


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    return args.command(args)
