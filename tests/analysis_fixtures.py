"""Builds synthetic traces for the analysis tests: only the fields the metrics read are varied."""

from datetime import UTC, datetime, timedelta
from typing import Any

from backread_exp.model import Usage
from backread_exp.scoring import ProbeResult
from backread_exp.trace import ToolCall, Trace

START = datetime(2026, 11, 26, 12, 0, 0, tzinfo=UTC)
ONE_IN_ONE_OUT = Usage(1, 0, 0, 1)
LIMIT = "Search limit reached: 3 searches per question. Answer now from what you have."


def reply(stop_reason: str = "end_turn", cache_read: int = 0) -> dict[str, Any]:
    return {
        "type": "message",
        "role": "assistant",
        "content": [],
        "stop_reason": stop_reason,
        "usage": {
            "input_tokens": 1,
            "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": cache_read,
            "output_tokens": 1,
        },
    }


def trace(
    arm: str,
    case_id: str,
    cycle: int,
    key: str,
    family: str,
    score: float,
    *,
    answer: object = "A",
    format: str = "single",
    stop_reason: str = "end_turn",
    answered: bool = True,
    abstained: bool = False,
    expects_abstention: bool = False,
    stale_possible: bool = False,
    stale: bool = False,
    trap_possible: bool = False,
    trapped: bool = False,
    searches: int = 0,
    usage: Usage = ONE_IN_ONE_OUT,
    usd: float = 0.0,
    model: str = "fake",
    replies: list[dict[str, Any]] | None = None,
    started: int = 0,
) -> Trace:
    """One trace. `searches` tool calls are recorded; any past the third get the limit text."""
    calls = [
        ToolCall(
            id=f"toolu_{i}",
            name="search_conversation",
            input={"query": "q"},
            result=LIMIT if i >= 3 else "No matches.",
        )
        for i in range(searches)
    ]
    return Trace(
        run_id="run-fixture",
        arm=arm,
        model=model,
        effort="high",
        case_id=case_id,
        cycle=cycle,
        question_key=key,
        family=family,
        context_ref="0" * 64,
        tool_calls=calls,
        replies=replies if replies is not None else [reply(stop_reason)],
        answer=answer,
        result=ProbeResult(
            key=key,
            category="abstention" if expects_abstention else "decision_state",
            format=format,
            origin_cycle=0,
            score=score,
            answered=answered,
            abstained=abstained,
            expects_abstention=expects_abstention,
            stale_possible=stale_possible,
            stale=stale,
            trap_possible=trap_possible,
            trapped=trapped,
            family=family,
        ),
        usage=usage,
        usd=usd,
        started_at=START + timedelta(seconds=started),
        finished_at=START + timedelta(seconds=started + 1),
    )
