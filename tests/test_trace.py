"""Traces round-trip, store each context once, and let an interrupted run resume."""

import gzip
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from backread_exp.model import Usage, text_reply, tool_call_reply
from backread_exp.scoring import ProbeResult
from backread_exp.trace import (
    CONTEXTS,
    TRACES,
    ToolCall,
    Trace,
    TraceWriter,
    context_ref,
    read_contexts,
    read_traces,
)

START = datetime(2026, 11, 26, 12, 0, 0, 123456, tzinfo=UTC)
MEMORY = "## Decisions\n- Staging uses port 8443.\n- Billing is owned by the payments team."


def make_trace(
    writer: TraceWriter, key: str = "q1", context: str = MEMORY, **changes: object
) -> Trace:
    trace = Trace(
        run_id="run-test",
        arm="search",
        model="fake",
        effort="high",
        case_id="mixed-elite-c4-27718baeca50600b",
        cycle=4,
        question_key=key,
        family="decision",
        context_ref=writer.store_context(context),
        tool_calls=[
            ToolCall(
                id="toolu_1",
                name="search",
                input={"query": "staging port"},
                result="[turn 12] Staging moved to port 8443 — confirmed.",
            )
        ],
        replies=[
            tool_call_reply("search", {"query": "staging port"}, "toolu_1").raw,
            text_reply('{"answer": "8443"}', Usage(1200, 0, 0, 40)).raw,
        ],
        answer="8443",
        result=ProbeResult(
            key=key,
            category="decision",
            format="value",
            origin_cycle=2,
            score=1.0,
            answered=True,
            stale_possible=True,
        ),
        usage=Usage(input=2400, cache_write=0, cache_read=300, output=95),
        usd=0.0031,
        started_at=START,
        finished_at=START + timedelta(seconds=3.25),
    )
    return replace(trace, **changes)  # type: ignore[arg-type]


def test_round_trip(tmp_path: Path) -> None:
    with TraceWriter(tmp_path) as writer:
        written = [
            make_trace(writer, "q1"),
            make_trace(writer, "q2", answer=["A", "C"], tool_calls=[], usd=0.0),
            make_trace(writer, "q3", answer=None, context="another memory"),
        ]
        for trace in written:
            writer.write(trace)
        assert list(read_traces(tmp_path)) == written  # readable while the run is open

    assert sorted(p.name for p in tmp_path.iterdir()) == [f"{CONTEXTS}.gz", f"{TRACES}.gz"]
    assert list(read_traces(tmp_path)) == written
    assert read_contexts(tmp_path) == {
        context_ref(MEMORY): MEMORY,
        context_ref("another memory"): "another memory",
    }


def test_large_context_is_stored_once(tmp_path: Path) -> None:
    # About 60,000 tokens of varied text, so gzip alone could not hide a repeated copy.
    conversation = "\n".join(
        f"turn {n}: ticket {n * 7919 % 100_003} owner {n % 97}" for n in range(9_000)
    )
    assert len(conversation) > 240_000
    with TraceWriter(tmp_path) as writer:
        for n in range(19):
            writer.write(make_trace(writer, f"q{n}", context=conversation))
        traces_size = (tmp_path / TRACES).stat().st_size
        contexts_size = (tmp_path / CONTEXTS).stat().st_size

    assert read_contexts(tmp_path) == {context_ref(conversation): conversation}
    assert contexts_size < len(json.dumps(conversation)) + 200  # one copy, JSON-escaped
    assert traces_size < 19 * 5_000
    assert {trace.context_ref for trace in read_traces(tmp_path)} == {context_ref(conversation)}


def test_resume_skips_completed_questions(tmp_path: Path) -> None:
    with TraceWriter(tmp_path) as writer:
        first = [make_trace(writer, "q1"), make_trace(writer, "q2")]
        for trace in first:
            writer.write(trace)

    with TraceWriter(tmp_path) as writer:
        assert writer.is_done(("search", first[0].case_id, 4, "q1"))
        assert writer.is_done(("search", first[0].case_id, 4, "q2"))
        assert not writer.is_done(("search", first[0].case_id, 4, "q3"))
        assert not writer.is_done(("summary", first[0].case_id, 4, "q1"))
        assert not writer.is_done(("search", first[0].case_id, 0, "q1"))
        with pytest.raises(ValueError, match="already has a trace"):
            writer.write(make_trace(writer, "q1"))
        third = make_trace(writer, "q3")
        writer.write(third)

    assert list(read_traces(tmp_path)) == [*first, third]
    assert len(read_contexts(tmp_path)) == 1


def test_resume_after_interruption_drops_torn_line(tmp_path: Path) -> None:
    writer = TraceWriter(tmp_path)
    first = make_trace(writer, "q1")
    writer.write(first)
    # The process dies mid-write: no close, and half a line at the end of each file.
    with (tmp_path / TRACES).open("a") as file:
        file.write('{"schema": 1, "run_id": "run-te')
    with (tmp_path / CONTEXTS).open("a") as file:
        file.write('{"ref": "abc", "te')

    with TraceWriter(tmp_path) as resumed:
        assert resumed.is_done(first.question_id)
        second = make_trace(resumed, "q2", context="a context written after the crash")
        resumed.write(second)

    assert list(read_traces(tmp_path)) == [first, second]
    assert set(read_contexts(tmp_path)) == {
        context_ref(MEMORY),
        context_ref("a context written after the crash"),
    }


def test_trace_needs_a_stored_context(tmp_path: Path) -> None:
    with TraceWriter(tmp_path) as writer:
        trace = make_trace(writer, context_ref=context_ref("never stored"))
        with pytest.raises(ValueError, match="not stored"):
            writer.write(trace)


def test_unknown_schema_is_refused(tmp_path: Path) -> None:
    with TraceWriter(tmp_path) as writer:
        writer.write(make_trace(writer))
    lines = gzip.decompress((tmp_path / f"{TRACES}.gz").read_bytes()).decode().splitlines()
    line = json.loads(lines[0])
    line["schema"] = 2
    (tmp_path / f"{TRACES}.gz").write_bytes(gzip.compress((json.dumps(line) + "\n").encode()))
    with pytest.raises(ValueError, match="trace schema 2"):
        list(read_traces(tmp_path))


def test_gzipped_output_is_deterministic(tmp_path: Path) -> None:
    for run in ("a", "b"):
        with TraceWriter(tmp_path / run) as writer:
            writer.write(make_trace(writer))
    for name in (TRACES, CONTEXTS):
        assert (tmp_path / "a" / f"{name}.gz").read_bytes() == (
            tmp_path / "b" / f"{name}.gz"
        ).read_bytes()


def test_concurrent_writes(tmp_path: Path) -> None:
    def answer(n: int) -> None:
        writer.write(make_trace(writer, f"q{n}"))

    with TraceWriter(tmp_path) as writer, ThreadPoolExecutor(8) as pool:
        list(pool.map(answer, range(200)))
    keys = [trace.question_key for trace in read_traces(tmp_path)]
    assert sorted(keys) == sorted(f"q{n}" for n in range(200))
    assert len(read_contexts(tmp_path)) == 1


def test_unicode_line_breaks_survive_round_trip_and_resume(tmp_path: Path) -> None:
    # JSON leaves these unescaped; only "\n" may end a line.
    context = "pasted text\u2028line two\u2029paragraph\u0085next line\x0bend"
    with TraceWriter(tmp_path) as writer:
        first = make_trace(writer, "q1", context=context, answer="a\u2028b")
        writer.write(first)

    with TraceWriter(tmp_path) as writer:
        assert writer.is_done(first.question_id)
        second = make_trace(writer, "q2", context=context)
        writer.write(second)

    assert list(read_traces(tmp_path)) == [first, second]
    assert read_contexts(tmp_path) == {context_ref(context): context}
