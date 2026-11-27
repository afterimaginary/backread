"""The `backread` command: `search` and `get` over a Claude Code transcript. Standard library only.

`backread search <words>` prints up to 3 capped snippets from the conversation before the last
compaction, each with a handle. `backread get <handle>` prints that record, capped at 4,000
characters. Both read the newest transcript for the working directory unless `--transcript`
names one. Output is plain text written for an agent to read.

Exit status: 0 when something was printed, 1 when nothing was found (no match, or nothing to
search yet), 2 when the command couldn't run (bad arguments, an unknown handle, no transcript).
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from backread import __version__
from backread.search import tokenize
from backread.store import Loaded, TranscriptNotFound, find_transcript, load
from backread.transcript import Record

FOUND = 0
NOTHING_FOUND = 1
CANNOT_RUN = 2

GET_CHARS = 4000
"""The most characters of a record `backread get` prints."""

EXIT_STATUS = (
    "exit status: 0 printed results; 1 found nothing (no match, or nothing to search yet); "
    "2 could not run (bad arguments, unknown handle, transcript not found or unreadable)"
)


def main(argv: Sequence[str] | None = None) -> int:
    """Runs the command and returns its exit status."""
    args = _parser().parse_args(argv)
    try:
        path = Path(args.transcript).expanduser() if args.transcript else find_transcript()
        loaded = load(path)
    except TranscriptNotFound as error:
        print(error, file=sys.stderr)
        return CANNOT_RUN
    except OSError as error:
        print(f"Could not read the transcript: {error}", file=sys.stderr)
        return CANNOT_RUN
    if (message := loaded.transcript.message) is not None:
        print(message)
        return NOTHING_FOUND
    if args.command == "search":
        return search(loaded, " ".join(args.words))
    return get(loaded, args.handle)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="backread",
        description="Search the conversation a Claude Code context summary replaced.",
        epilog=EXIT_STATUS,
    )
    parser.add_argument("--version", action="version", version=f"backread {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    transcript = argparse.ArgumentParser(add_help=False)
    transcript.add_argument(
        "--transcript",
        metavar="PATH",
        help="the main session transcript to read (default: the newest for this folder)",
    )
    search_command = commands.add_parser(
        "search",
        parents=[transcript],
        help="print up to 3 snippets matching the words, each with a handle",
        epilog=EXIT_STATUS,
    )
    search_command.add_argument("words", nargs="+", help="words to search for")
    get_command = commands.add_parser(
        "get",
        parents=[transcript],
        help=f"print the record a handle names, up to {GET_CHARS:,} characters",
        epilog=EXIT_STATUS,
    )
    get_command.add_argument("handle", help="a handle printed by `backread search`")
    return parser


def search(loaded: Loaded, query: str) -> int:
    """Prints the best snippets for `query` and returns the exit status."""
    if not tokenize(query):
        print(
            f'"{query}" has no words to search for, only common words or punctuation. Search for '
            "words that would appear as written: names, numbers, file names, error text."
        )
        return CANNOT_RUN
    snippets = loaded.index.search(query)
    transcript = loaded.transcript
    if not snippets:
        print(
            f'No matches for "{query}" in the conversation before the last compaction '
            f"({len(transcript.records):,} records searched). Try other words that would appear "
            "as written: names, numbers, file names, error text."
        )
        return NOTHING_FOUND
    print(
        "Matches from the conversation before the last compaction "
        f"(session {transcript.path.stem}), best first:"
    )
    for snippet in snippets:
        chunk = loaded.index.chunk(snippet.handle)
        handle = snippet.record_id if chunk.start == 0 else snippet.handle
        print(f"\n[{handle}] {describe(transcript.record(snippet.record_id))}")
        print(snippet.text)
    print("\n`backread get <handle>` prints the whole record.")
    return FOUND


def get(loaded: Loaded, handle: str) -> int:
    """Prints the record `handle` names, capped, and returns the exit status.

    A handle is a record's (`L42`, `L42.2`, `<agent>:L17`) or a snippet's chunk (`L42#3`); a
    chunk handle prints the record from that chunk on.
    """
    record_handle, _, _ = handle.partition("#")
    try:
        record = loaded.transcript.record(record_handle)
        start = loaded.index.chunk(handle).start if "#" in handle else 0
    except KeyError:
        print(
            f'No record "{handle}" in the conversation before the last compaction. Use a handle '
            "that `backread search` printed, such as L42, L42.2, L42#1 or <agent>:L17.",
            file=sys.stderr,
        )
        return CANNOT_RUN
    text = record.text
    end = min(len(text), start + GET_CHARS)
    print(f"[{record.handle}] {describe(record)}")
    print(text[start:end])
    if end < len(text):
        more = _chunk_at(loaded, record.handle, end)
        print(
            f"\n[Cut: characters {start + 1:,} to {end:,} of {len(text):,}. "
            f"`backread get {more}` continues.]"
        )
    elif start > 0:
        print(
            f"\n[Characters {start + 1:,} to {end:,} of {len(text):,}. "
            f"`backread get {record.handle}` prints it from the start.]"
        )
    return FOUND


def _chunk_at(loaded: Loaded, record_handle: str, offset: int) -> str:
    """The handle of the last chunk of a record that starts at or before `offset`."""
    found = f"{record_handle}#0"
    number = 0
    while True:
        try:
            chunk = loaded.index.chunk(f"{record_handle}#{number}")
        except KeyError:
            return found
        if chunk.start > offset:
            return found
        found = chunk.handle
        number += 1


def describe(record: Record) -> str:
    """What a record is, where it came from and when, in a few words."""
    tool = record.tool or "a tool"
    what = {
        "user": "user message",
        "assistant": "assistant message",
        "tool_call": f"call to {tool}",
        "tool_result": f"result from {tool}",
        "file": "attached file",
        "message": "delivered message",
        "summary": "summary of an earlier compaction",
    }[record.kind]
    parts = [what]
    if record.agent is not None:
        parts.append(f"in subagent {record.agent}")
    if record.timestamp is not None:
        zone = " UTC" if record.timestamp.endswith("Z") else ""
        parts.append(record.timestamp[:16].replace("T", " ") + zone)
    if record.preserved:
        parts.append("still in context after the summary")
    return ", ".join(parts)
