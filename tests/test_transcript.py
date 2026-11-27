"""The transcript parser, against the captured Claude Code fixtures and edited copies of them."""

import ast
import json
import shutil
import sys
from pathlib import Path
from typing import cast

import pytest

from backread import transcript
from backread.search import Index
from backread.transcript import NO_COMPACTION, Transcript, read

ROOT = Path(__file__).parents[1]
PROJECT = ROOT / "tests" / "fixtures" / "claude-code" / "2.1.327" / "projects" / "-work-scratch"
SESSION = "00000000-0000-4000-8000-000000000001"
MAIN = PROJECT / f"{SESSION}.jsonl"
AGENT = "a08def6cfa45fe315"
BOUNDARY_LINE = 71  # the `compact_boundary` record in MAIN


def handles(result: Transcript) -> list[str]:
    return [record.handle for record in result.records]


def lines() -> list[str]:
    return MAIN.read_text().splitlines(keepends=True)


@pytest.fixture
def session(tmp_path: Path) -> Path:
    """A copy of the captured session, main transcript and subagent folder, to edit."""
    shutil.copytree(PROJECT, tmp_path / "project")
    return tmp_path / "project" / f"{SESSION}.jsonl"


def test_imports_only_the_standard_library() -> None:
    tree = ast.parse(Path(transcript.__file__).read_text())
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported <= sys.stdlib_module_names


def test_the_fixture_gives_the_conversation_before_the_compaction() -> None:
    result = read(MAIN)
    assert result.compacted
    assert result.malformed == 0
    assert result.message is None
    assert [(r.handle, r.kind, r.tool) for r in result.records] == [
        ("L4", "user", None),
        ("L29", "tool_call", "Read"),
        ("L30", "tool_result", "Read"),
        ("L31", "tool_call", "Read"),
        ("L32", "tool_result", "Read"),
        ("L33", "tool_call", "Bash"),
        ("L34", "tool_result", "Bash"),
        ("L49", "tool_call", "Agent"),
        ("L53", "tool_result", "Agent"),
        ("L63", "assistant", None),
        (f"{AGENT}:L1", "user", None),
        (f"{AGENT}:L16", "tool_call", "Grep"),
        (f"{AGENT}:L17", "tool_result", "Grep"),
        (f"{AGENT}:L24", "tool_call", "SubagentHandback"),
        (f"{AGENT}:L25", "tool_result", "SubagentHandback"),
    ]


def test_handles_name_the_line_the_text_came_from() -> None:
    main = lines()
    agent = (PROJECT / SESSION / "subagents" / f"agent-{AGENT}.jsonl").read_text().splitlines()
    for record in read(MAIN).records:
        source = agent if record.agent else main
        number = int(record.handle.rsplit("L", 1)[1])
        line = json.loads(source[number - 1])
        assert record.agent in (None, AGENT)
        assert record.handle.startswith(f"{AGENT}:") == (record.agent == AGENT)
        assert record.timestamp == line["timestamp"]
        # The record's text, or for a tool call its tool name, is a value in that line.
        needle = record.tool if record.kind == "tool_call" else record.text
        assert needle in strings(line)


def strings(value: object) -> set[str]:
    """Every string value nested anywhere in a parsed JSON value."""
    if isinstance(value, str):
        return {value}
    if isinstance(value, dict):
        return {s for item in cast(dict[str, object], value).values() for s in strings(item)}
    if isinstance(value, list):
        return {s for item in cast(list[object], value) for s in strings(item)}
    return set()


def test_the_text_dropped_by_the_summary_is_searchable() -> None:
    records = read(MAIN).records
    bread = read(MAIN).record("L32")
    assert bread.kind == "tool_result"
    assert "Clementine" in bread.text
    assert "1:5:5" in bread.text
    assert any("organic compound" in record.text for record in records if record.agent == AGENT)


def test_nothing_from_the_boundary_on_is_included() -> None:
    texts = " ".join(record.text for record in read(MAIN).records)
    assert "This session is being continued" not in texts  # the summary
    assert "From memory and without using tools" not in texts  # the question after it
    assert "<command-name>/compact" not in texts
    main = [h for h in handles(read(MAIN)) if ":" not in h]
    assert all(int(h.removeprefix("L").split(".")[0]) < BOUNDARY_LINE for h in main)


def test_skipped_records_leave_out_context_noise() -> None:
    result = read(MAIN)
    kinds = {record.kind for record in result.records}
    assert kinds == {"user", "assistant", "tool_call", "tool_result"}
    # The subagent's system reminder (isMeta) and the empty thinking blocks are not records.
    assert not any("<system-reminder>" in record.text for record in result.records)
    assert all(record.text.strip() for record in result.records)


def test_preserved_messages_are_marked() -> None:
    preserved = [record.handle for record in read(MAIN).records if record.preserved]
    assert preserved == ["L63"]  # the final response; its thinking block has no text


def test_tool_results_name_their_tool() -> None:
    result = read(MAIN)
    assert result.record("L30").tool == "Read"
    assert result.record("L53").tool == "Agent"
    assert result.record(f"{AGENT}:L17").tool == "Grep"


def test_record_looks_up_a_handle() -> None:
    result = read(MAIN)
    assert result.record("L4").text.startswith("Read notes/garden.md")
    with pytest.raises(KeyError):
        result.record("L5")


def test_records_feed_the_search_index() -> None:
    result = read(MAIN)
    index = Index((record.handle, record.text) for record in result.records)
    top = index.search("brake pads percent")
    assert top
    assert result.record(top[0].record_id).text


def test_no_compaction_gives_nothing_and_says_why(tmp_path: Path) -> None:
    path = tmp_path / "session.jsonl"
    path.write_text("".join(lines()[: BOUNDARY_LINE - 1]))
    result = read(path)
    assert not result.compacted
    assert result.records == ()
    assert result.message == NO_COMPACTION
    assert "no compaction" in NO_COMPACTION


def test_an_empty_file_has_no_compaction(tmp_path: Path) -> None:
    path = tmp_path / "session.jsonl"
    path.write_text("")
    assert read(path).message == NO_COMPACTION


def test_a_compaction_with_nothing_before_it_says_so(tmp_path: Path) -> None:
    path = tmp_path / "session.jsonl"
    path.write_text(lines()[BOUNDARY_LINE - 1])
    result = read(path)
    assert result.compacted
    assert result.records == ()
    assert result.message is not None
    assert result.message != NO_COMPACTION


def test_a_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        read(tmp_path / "missing.jsonl")


def test_malformed_lines_are_skipped_and_counted(session: Path) -> None:
    original = lines()
    # Replacing the bookkeeping lines 1 to 3 keeps every other line number, so the handles hold.
    edited = [
        "not json\n",
        "[1, 2, 3]\n",
        "\n",  # blank: not counted
        *original[3:],
        '"a string"\n',
        '{"type": "user", "message": {"content": [{"type": "tool_res',  # cut off mid-write
    ]
    session.write_text("".join(edited))
    result = read(session)
    assert result.malformed == 4
    assert handles(result) == handles(read(MAIN))


def test_wrongly_shaped_records_are_skipped(session: Path) -> None:
    odd = [
        {"type": "user", "uuid": "u1", "message": "not a dict"},
        {"type": "user", "uuid": "u2", "message": {"content": 5}},
        {"type": "user", "uuid": "u3", "message": {"content": [5, "x", {"type": "image"}]}},
        {"type": "user", "uuid": "u4", "message": {"content": [{"type": "tool_result"}]}},
        {"type": "assistant", "uuid": "a1", "message": {"content": [{"type": "text"}]}},
        {"type": "assistant", "uuid": "a2", "message": None},
        {"type": "attachment", "uuid": "t1", "attachment": "x"},
        {"type": "attachment", "uuid": "t2", "attachment": {"type": "file", "content": 3}},
        {"type": "attachment", "uuid": "t3", "attachment": {"type": "queued_command"}},
        {"type": "system", "subtype": 7},
        {"type": 42},
        {"no": "type"},
        {"type": "brand-new-record", "uuid": "n1", "message": {"content": "hidden"}},
    ]
    original = lines()
    edited = original[: BOUNDARY_LINE - 1]
    edited += [json.dumps(record) + "\n" for record in odd]
    edited += original[BOUNDARY_LINE - 1 :]
    session.write_text("".join(edited))
    result = read(session)
    assert result.malformed == 0
    assert handles(result) == handles(read(MAIN))


def test_the_last_of_several_compactions_is_the_boundary(session: Path) -> None:
    original = lines()
    later = [
        json.dumps({"type": "user", "uuid": "late", "message": {"content": "the second topic"}}),
        second_boundary(original[BOUNDARY_LINE - 1]),
    ]
    session.write_text("".join(original) + "\n".join(later) + "\n")
    result = read(session)
    summary = [record for record in result.records if record.kind == "summary"]
    assert [record.handle for record in summary] == [f"L{BOUNDARY_LINE + 1}"]
    assert summary[0].text.startswith("This session is being continued")
    assert "L4" in handles(result)  # records before the first compaction are still there
    assert f"L{len(original) + 1}" in handles(result)
    assert result.record(f"L{len(original) + 1}").text == "the second topic"
    assert "From memory and without using tools" in result.record("L92").text
    # The first /compact command and its output are not records; its re-added files are.
    assert not any(h in handles(result) for h in ("L73", "L74", "L75"))
    assert result.record("L76").kind == "file"
    # Only the last boundary's preserved records are marked, and this one preserved none.
    assert not any(record.preserved for record in result.records)


def second_boundary(line: str) -> str:
    """A copy of the fixture's boundary record that preserves no messages."""
    boundary = json.loads(line)
    boundary["compactMetadata"]["preservedMessages"] = {"uuids": []}
    return json.dumps(boundary)


def test_handles_stay_the_same_as_the_session_grows(session: Path) -> None:
    before = read(session)
    with session.open("a") as file:
        file.write(json.dumps({"type": "user", "uuid": "x", "message": {"content": "more"}}))
        file.write("\n")
    after = read(session)
    assert after.records == before.records


def test_several_blocks_on_one_line_get_numbered_handles(session: Path) -> None:
    record = {
        "type": "user",
        "uuid": "multi",
        "message": {
            "content": [
                {"type": "text", "text": "first"},
                {"type": "image"},
                {"type": "text", "text": "second"},
            ]
        },
    }
    original = lines()
    edited = [*original[:3], json.dumps(record) + "\n", *original[4:]]  # replaces line 4
    session.write_text("".join(edited))
    result = read(session)
    assert result.record("L4.1").text == "first"
    assert result.record("L4.2").text == "second"
    assert "L4" not in handles(result)


def agent_file(folder: Path, agent: str, tool_use_id: str | None, text: str) -> None:
    """Writes a one-prompt subagent transcript, with a `.meta.json` when `tool_use_id` is set."""
    lines_ = [
        {"type": "user", "uuid": f"{agent}-1", "isSidechain": True, "message": {"content": text}},
    ]
    (folder / f"agent-{agent}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in lines_))
    if tool_use_id is not None:
        (folder / f"agent-{agent}.meta.json").write_text(json.dumps({"toolUseId": tool_use_id}))


def call(tool_use_id: str) -> str:
    record: dict[str, object] = {
        "type": "assistant",
        "uuid": f"call-{tool_use_id}",
        "message": {
            "content": [{"type": "tool_use", "id": tool_use_id, "name": "Agent", "input": {}}]
        },
    }
    return json.dumps(record) + "\n"


def test_only_subagents_started_before_the_boundary_are_included(session: Path) -> None:
    folder = session.with_suffix("") / "subagents"
    agent_file(folder, "after", "toolu_after", "started after the compaction")
    agent_file(folder, "stray", "toolu_nowhere", "no call starts this one")
    session.write_text(session.read_text() + call("toolu_after"))
    assert {record.agent for record in read(session).records} == {None, AGENT}


def test_nested_subagents_are_included(session: Path) -> None:
    folder = session.with_suffix("") / "subagents"
    agent_path = folder / f"agent-{AGENT}.jsonl"
    agent_path.write_text(agent_path.read_text() + call("toolu_nested"))
    agent_file(folder, "nested", "toolu_nested", "a subagent's own subagent")
    result = read(session)
    assert result.record("nested:L1").text == "a subagent's own subagent"
    assert result.record("nested:L1").agent == "nested"


def test_a_subagent_without_meta_is_found_by_its_tool_result(session: Path) -> None:
    folder = session.with_suffix("") / "subagents"
    (folder / f"agent-{AGENT}.meta.json").unlink()
    assert handles(read(session)) == handles(read(MAIN))


def test_a_broken_subagent_meta_is_not_fatal(session: Path) -> None:
    folder = session.with_suffix("") / "subagents"
    (folder / f"agent-{AGENT}.meta.json").write_text("{not json")
    agent_file(folder, "orphan", None, "no meta and no tool result")
    (folder / "agent-orphan.meta.json").write_text("[]")
    assert handles(read(session)) == handles(read(MAIN))


def test_malformed_subagent_lines_are_counted(session: Path) -> None:
    agent_path = session.with_suffix("") / "subagents" / f"agent-{AGENT}.jsonl"
    agent_path.write_text(agent_path.read_text() + "garbage\n")
    assert read(session).malformed == 1


def test_no_subagent_folder_is_fine(session: Path) -> None:
    shutil.rmtree(session.with_suffix(""))
    result = read(session)
    assert {record.agent for record in result.records} == {None}
    assert result.record("L4")


def test_the_subagent_report_is_kept_once(session: Path) -> None:
    report = "Exact line (line 5)"
    result = read(session)
    assert [r.handle for r in result.records if report in r.text] == [f"{AGENT}:L24"]
    # Without the subagent's transcript, the delivered copy is the only one, so it is kept.
    (session.with_suffix("") / "subagents" / f"agent-{AGENT}.jsonl").unlink()
    result = read(session)
    assert [r.handle for r in result.records if report in r.text] == ["L54"]
    assert result.record("L54").kind == "message"


def test_subagent_turns_written_after_the_boundary_are_left_out(session: Path) -> None:
    agent_path = session.with_suffix("") / "subagents" / f"agent-{AGENT}.jsonl"
    late = {
        "type": "user",
        "uuid": "late",
        "timestamp": "2099-01-01T00:00:00.000Z",
        "message": {"content": "written after the compaction"},
    }
    agent_path.write_text(agent_path.read_text() + json.dumps(late) + "\n")
    assert handles(read(session)) == handles(read(MAIN))


def test_a_tool_call_without_a_name_is_skipped_and_one_without_input_is_kept(
    session: Path,
) -> None:
    record: dict[str, object] = {
        "type": "assistant",
        "uuid": "calls",
        "message": {
            "content": [
                {"type": "tool_use", "id": "toolu_noname", "input": {"x": 1}},
                {"type": "tool_use", "id": "toolu_noinput", "name": "Ping"},
            ]
        },
    }
    original = lines()
    session.write_text("".join([*original[:3], json.dumps(record) + "\n", *original[4:]]))
    assert read(session).record("L4").text == "Ping"
