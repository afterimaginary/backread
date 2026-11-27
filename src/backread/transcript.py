"""Reads Claude Code transcript files into searchable records. Standard library only.

`read(path)` takes a main session transcript (`~/.claude/projects/<project>/<session-id>.jsonl`)
and returns the conversation from before its last compaction: the part a context summary
replaced. That is every conversation record above the last `compact_boundary` line, plus the
subagent transcripts started from it (`<session-id>/subagents/agent-<agentId>.jsonl`).

Each record becomes a `Record` with text to search and a handle. A handle names the file line the
text came from, `L42` in the main transcript or `<agentId>:L17` in a subagent's, with `.1`, `.2`
and so on added when one line holds several searchable blocks. Transcripts are only ever
appended to, so a handle keeps pointing at the same text as the session grows and compacts
again.

The format is undocumented and changes between versions; this follows Claude Code 2.1.327, as
described in docs/transcript-format.md. Anything unexpected is skipped, never fatal: lines that
aren't JSON objects, record types this module doesn't know, and fields with the wrong shape.
"""

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Literal, cast

type Kind = Literal["user", "assistant", "tool_call", "tool_result", "file", "message", "summary"]
"""What a record holds: a user's prompt or text, the assistant's text, a tool call, a tool's
result, a file attached for the model, a message delivered between turns (such as a subagent's
report), or an earlier compaction's summary."""

NO_COMPACTION = (
    "This transcript has no compaction yet, so nothing has been summarised away: the whole "
    "conversation is still in context and there is nothing to search."
)

BOUNDARY_SUBTYPE = "compact_boundary"

# A slash command and its output, which Claude Code writes as user records without `isMeta`.
COMMAND_RECORD = re.compile(r"\s*<(command-name|command-message|local-command-stdout)>")

# A subagent's report delivered into the main conversation. The subagent's own transcript holds
# the same text, so the delivered copy is left out when that transcript is included.
AGENT_MESSAGE = re.compile(r'\s*<agent-message from="([^"]+)">')

type Json = dict[str, object]


@dataclass(frozen=True)
class Record:
    """One searchable piece of the conversation from before the last compaction."""

    handle: str
    kind: Kind
    text: str
    agent: str | None = None
    """The subagent whose transcript this came from, or `None` for the main transcript."""
    tool: str | None = None
    """The tool called, for a `tool_call` or `tool_result`."""
    timestamp: str | None = None
    preserved: bool = False
    """The model still sees this verbatim after the summary, so finding it here is not
    recovering anything the summary dropped."""


@dataclass(frozen=True)
class Transcript:
    """What `read` found in one session transcript."""

    path: Path
    records: tuple[Record, ...]
    compacted: bool
    """Whether the main transcript has a compaction boundary."""
    malformed: int = 0
    """Lines skipped because they weren't JSON objects, across all files read."""

    @cached_property
    def _by_handle(self) -> dict[str, Record]:
        return {record.handle: record for record in self.records}

    @property
    def message(self) -> str | None:
        """Why there is nothing to search, or `None` when there are records."""
        if not self.compacted:
            return NO_COMPACTION
        if not self.records:
            return "The conversation before the last compaction holds no searchable text."
        return None

    def record(self, handle: str) -> Record:
        """The record a handle names. Raises `KeyError` for an unknown handle."""
        return self._by_handle[handle]


def read(path: Path | str) -> Transcript:
    """The searchable records from before the last compaction in a main session transcript.

    A transcript with no compaction gives no records, and `Transcript.message` says why.
    Raises `OSError` only when the main transcript itself can't be read.
    """
    path = Path(path)
    lines, malformed = _parse_lines(path)
    boundary = _last_boundary(lines)
    if boundary is None:
        return Transcript(path, (), compacted=False, malformed=malformed)

    preserved = _preserved_uuids(lines[boundary][1])
    cutoff = lines[boundary][1].get("timestamp")
    before = lines[:boundary]
    agents = list(_subagents(path, before))
    reported = {agent for agent, _, _ in agents}
    records = list(_records(before, "", None, preserved, reported))
    for agent, agent_lines, bad in agents:
        malformed += bad
        if isinstance(cutoff, str):
            agent_lines = _until(agent_lines, cutoff)
        records.extend(_records(agent_lines, f"{agent}:", agent, set(), set()))
    return Transcript(path, tuple(records), compacted=True, malformed=malformed)


def _until(lines: list[tuple[int, Json]], cutoff: str) -> list[tuple[int, Json]]:
    """The lines written up to `cutoff`: a subagent still running when the compaction happened
    keeps appending to its transcript after it. Files are written in order, so the first line
    stamped later than the boundary ends the part before it."""
    for position, (_, record) in enumerate(lines):
        timestamp = record.get("timestamp")
        if isinstance(timestamp, str) and timestamp > cutoff:
            return lines[:position]
    return lines


def _parse_lines(path: Path) -> tuple[list[tuple[int, Json]], int]:
    """Each JSON object line with its 1-based line number, and how many lines weren't one.
    Blank lines are neither."""
    parsed: list[tuple[int, Json]] = []
    malformed = 0
    with path.open(encoding="utf-8", errors="replace") as file:
        for number, line in enumerate(file, start=1):
            if not line.strip():
                continue
            if (record := parse_line(line)) is None:
                malformed += 1
            else:
                parsed.append((number, record))
    return parsed, malformed


def parse_line(line: str) -> Json | None:
    """One transcript line as a JSON object, or `None` when it isn't one."""
    try:
        value: object = json.loads(line)
    except ValueError:
        return None
    return cast(Json, value) if isinstance(value, dict) else None


def _last_boundary(lines: list[tuple[int, Json]]) -> int | None:
    """The position in `lines` of the last compaction boundary, if there is one."""
    for position in range(len(lines) - 1, -1, -1):
        if is_boundary(lines[position][1]):
            return position
    return None


def is_boundary(record: Json) -> bool:
    """Whether a parsed transcript line is a compaction boundary."""
    return record.get("type") == "system" and record.get("subtype") == BOUNDARY_SUBTYPE


def _preserved_uuids(boundary: Json) -> set[str]:
    preserved = _dict(_dict(boundary.get("compactMetadata")).get("preservedMessages"))
    return {uuid for uuid in _list(preserved.get("uuids")) if isinstance(uuid, str)}


def _subagents(
    path: Path, before: list[tuple[int, Json]]
) -> Iterator[tuple[str, list[tuple[int, Json]], int]]:
    """Each subagent started from the conversation before the boundary, directly or from
    another such subagent, with its parsed lines and malformed-line count, in agent-id order.

    A subagent is included when the `tool_use` its `.meta.json` names is in the main
    transcript before the boundary or in an included subagent's transcript, or when a tool
    result there names its agent id. Unreadable subagent files are skipped."""
    folder = path.with_suffix("") / "subagents"
    if not folder.is_dir():
        return
    started_by: dict[str, str | None] = {}
    for agent_path in sorted(folder.glob("agent-*.jsonl")):
        agent = agent_path.name.removeprefix("agent-").removesuffix(".jsonl")
        started_by[agent] = _meta_tool_use_id(folder / f"agent-{agent}.meta.json")

    calls, agents = _started(before)
    included: dict[str, tuple[list[tuple[int, Json]], int]] = {}
    growing = True
    while growing:
        growing = False
        for agent, tool_use_id in started_by.items():
            if agent in included or (agent not in agents and tool_use_id not in calls):
                continue
            try:
                agent_lines, bad = _parse_lines(folder / f"agent-{agent}.jsonl")
            except OSError:
                continue
            included[agent] = (agent_lines, bad)
            more_calls, more_agents = _started(agent_lines)
            calls |= more_calls
            agents |= more_agents
            growing = True
    for agent in sorted(included):
        yield agent, *included[agent]


def _meta_tool_use_id(meta_path: Path) -> str | None:
    """The id of the `tool_use` that started a subagent, from its `.meta.json`, if readable."""
    try:
        meta: object = json.loads(meta_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None
    tool_use_id = _dict(meta).get("toolUseId")
    return tool_use_id if isinstance(tool_use_id, str) else None


def _started(lines: list[tuple[int, Json]]) -> tuple[set[str], set[str]]:
    """The `tool_use` ids called in these lines, and the agent ids their tool results name."""
    calls: set[str] = set()
    agents: set[str] = set()
    for _, record in lines:
        if record.get("type") == "assistant":
            for block in _blocks(record):
                block_id = block.get("id")
                if block.get("type") == "tool_use" and isinstance(block_id, str):
                    calls.add(block_id)
        agent = _dict(record.get("toolUseResult")).get("agentId")
        if record.get("type") == "user" and isinstance(agent, str):
            agents.add(agent)
    return calls, agents


def _records(
    lines: list[tuple[int, Json]],
    prefix: str,
    agent: str | None,
    preserved: set[str],
    reported: set[str],
) -> Iterator[Record]:
    """The searchable records in one file's lines, in file order. Reports delivered from the
    agents in `reported` are left out."""
    tools: dict[str, str] = {}
    for number, record in lines:
        pieces = list(_pieces(record, tools, reported))
        timestamp = record.get("timestamp")
        for index, (kind, text, tool) in enumerate(pieces, start=1):
            handle = f"{prefix}L{number}" + (f".{index}" if len(pieces) > 1 else "")
            yield Record(
                handle=handle,
                kind=kind,
                text=text,
                agent=agent,
                tool=tool,
                timestamp=timestamp if isinstance(timestamp, str) else None,
                preserved=record.get("uuid") in preserved,
            )


type Piece = tuple[Kind, str, str | None]
"""The searchable text in a record: its kind, its text and, for a tool call or result, the tool."""


def _pieces(record: Json, tools: dict[str, str], reported: set[str]) -> Iterator[Piece]:
    """The searchable text in one record. Records `tool_use` names in `tools` so later results
    can say which tool they answer."""
    kind = record.get("type")
    if kind == "user":
        yield from _user_pieces(record, tools)
    elif kind == "assistant":
        yield from _assistant_pieces(record, tools)
    elif kind == "attachment":
        yield from _attachment_pieces(_dict(record.get("attachment")), reported)


def _user_pieces(record: Json, tools: dict[str, str]) -> Iterator[Piece]:
    if record.get("isMeta") is True:
        return
    content = _dict(record.get("message")).get("content")
    if isinstance(content, str):
        if (text := _nonblank(content)) and not COMMAND_RECORD.match(text):
            yield ("summary" if record.get("isCompactSummary") is True else "user"), text, None
        return
    for block in _blocks(record):
        block_type = block.get("type")
        if block_type == "text" and (text := _nonblank(block.get("text"))):
            yield "user", text, None
        elif block_type == "tool_result" and (text := _nonblank(_result_text(block))):
            tool_use_id = block.get("tool_use_id")
            yield (
                "tool_result",
                text,
                tools.get(tool_use_id) if isinstance(tool_use_id, str) else None,
            )


def _assistant_pieces(record: Json, tools: dict[str, str]) -> Iterator[Piece]:
    for block in _blocks(record):
        block_type = block.get("type")
        if block_type == "text" and (text := _nonblank(block.get("text"))):
            yield "assistant", text, None
        elif block_type == "tool_use" and isinstance(name := block.get("name"), str):
            if isinstance(block_id := block.get("id"), str):
                tools[block_id] = name
            arguments = block.get("input")
            arguments = "" if arguments is None else json.dumps(arguments, ensure_ascii=False)
            yield "tool_call", f"{name} {arguments}".rstrip(), name


def _attachment_pieces(attachment: Json, reported: set[str]) -> Iterator[Piece]:
    attachment_type = attachment.get("type")
    if attachment_type == "file":
        content = _dict(_dict(attachment.get("content")).get("file")).get("content")
        if text := _nonblank(content):
            filename = attachment.get("filename")
            yield "file", (f"{filename}\n" if isinstance(filename, str) else "") + text, None
    elif attachment_type == "queued_command" and (text := _nonblank(attachment.get("prompt"))):
        sender = AGENT_MESSAGE.match(text)
        if not (sender and sender.group(1) in reported):
            yield "message", text, None


def _result_text(block: Json) -> str:
    """A tool result's text: a string, or the text blocks of a list joined by blank lines."""
    content = block.get("content")
    if isinstance(content, str):
        return content
    texts = [_dict(item).get("text") for item in _list(content)]
    return "\n\n".join(text for text in texts if isinstance(text, str))


def _nonblank(text: object) -> str | None:
    """`text` if it is a string with something other than whitespace in it."""
    return text if isinstance(text, str) and text.strip() else None


def _blocks(record: Json) -> list[Json]:
    """The dict blocks of a record's `message.content` list; empty for anything else."""
    content = _dict(record.get("message")).get("content")
    return [cast(Json, block) for block in _list(content) if isinstance(block, dict)]


def _dict(value: object) -> Json:
    return cast(Json, value) if isinstance(value, dict) else {}


def _list(value: object) -> list[object]:
    return cast(list[object], value) if isinstance(value, list) else []
