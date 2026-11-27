"""The plugin's post-compaction hook: prints one line for Claude Code to add to the context.

Claude Code runs it after every compaction, as a `SessionStart` hook with the `compact` matcher,
and adds what it prints to the context after the summary. The line is `NUDGE` followed by the
`backread search` command for this session's transcript, which the hook reads from the
`transcript_path` field of its input. The whole line stays under `MAX_CHARS`.
"""

import json
import shlex
import sys
from pathlib import Path
from typing import TextIO, cast

NUDGE = (
    "The summary in <context> may be out of date: check exact values, owners, dates and rules"
    " with the search tool before answering."
)
"""The sentence the hook adds, the one place it is written. For now it is `search-nudged`'s,
frozen in PLAN.md, until REPORT.md names the search arm that did best."""

MAX_CHARS = 300
"""The hook's output, the line and its newline, is shorter than this."""


def line(transcript_path: str | None, home: Path) -> str:
    """The line for a session whose main transcript is at `transcript_path`.

    The command names the transcript, so it reads this session even when another one in the
    same folder wrote last: by its whole path, or with a `*` for the project folder when the
    whole path doesn't fit, or not at all when neither fits or the path is unknown. The `*` form
    is quoted, and `backread` expands it, so it works whether or not a shell sees it.
    """
    lead = f"{NUDGE} The search tool is `backread search <words>"
    for transcript in _spellings(transcript_path, home):
        text = f"{lead} --transcript {transcript}`."
        if len(text) + 1 < MAX_CHARS:
            return text
    return f"{lead}`."


def _spellings(transcript_path: str | None, home: Path) -> list[str]:
    """Ways to name the transcript on a shell command line, longest first."""
    if not transcript_path:
        return []
    path = Path(transcript_path)
    whole = _quoted(path, home)
    projects = path.parent.parent
    if path.suffix != ".jsonl" or projects.name != "projects":
        return [whole]
    return [whole, shlex.quote(f"{_tilde(projects, home)}/*/{path.name}")]


def _quoted(path: Path, home: Path) -> str:
    """`path` quoted for a shell, starting with an unquoted `~` when it is under `home`."""
    if path.is_relative_to(home) and path != home:
        return "~/" + shlex.quote(path.relative_to(home).as_posix())
    return shlex.quote(str(path))


def _tilde(path: Path, home: Path) -> str:
    """`path`, starting with `~` when it is under `home`."""
    if path.is_relative_to(home) and path != home:
        return f"~/{path.relative_to(home).as_posix()}"
    return str(path)


def main(stdin: TextIO = sys.stdin, stdout: TextIO = sys.stdout) -> int:
    """Reads the hook input from `stdin`, prints the line and returns 0.

    Prints nothing when the session didn't start from a compaction. Input that isn't the JSON
    object Claude Code sends still gets the line, without the transcript.
    """
    try:
        hook_input = json.loads(stdin.read())
    except ValueError:
        hook_input = None
    fields = cast(dict[str, object], hook_input) if isinstance(hook_input, dict) else {}
    if fields.get("source", "compact") != "compact":
        return 0
    transcript_path = fields.get("transcript_path")
    print(
        line(transcript_path if isinstance(transcript_path, str) else None, Path.home()),
        file=stdout,
    )
    return 0
