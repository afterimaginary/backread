"""The model interface: the scripted fake model, and the Anthropic client against saved responses.

The client tests run the real SDK over an in-memory HTTP transport, so they check the request
body the SDK would send and how it parses replies and errors, without touching the network.
The saved replies are real ones from the pilot's traces, with their ids replaced; the refusal
and the error bodies are written by hand, since no run has hit one. See the fixtures' README.
"""

import gzip
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import anthropic
import httpx2
import pytest
from anthropic.lib.credentials import AccessToken
from anthropic.types import MessageParam, ToolParam

from backread_exp.model import (
    AnthropicModel,
    FakeModel,
    Model,
    ScriptExhaustedError,
    Usage,
    refusal_reply,
    text_reply,
    tool_call_reply,
    with_cache_breakpoints,
)

ROOT = Path(__file__).parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "anthropic"
PILOT_TRACES = ROOT / "results" / "runs" / "pilot-1-69c269f" / "traces.jsonl.gz"

# Each real reply: the trace it came from, as (arm, case, cycle, question key), and its index there.
REAL_REPLIES = {
    "text": (
        (
            "ceiling",
            "mixed-elite-c4-600e64339fa1c0b3",
            0,
            "reference_resolution/pick_3_log_archival",
        ),
        0,
    ),
    "tool_use": (
        ("search", "mixed-elite-c4-24abb600bfb308a0", 0, "conditional_scope/until_freeze"),
        0,
    ),
    "tool_use_parallel": (
        ("search", "mixed-elite-c4-27718baeca50600b", 4, "numeric_precision/fact_incident"),
        0,
    ),
}
HAND_WRITTEN = ["refusal", "rate_limit_error", "overloaded_error", "invalid_request_error"]

SEARCH: ToolParam = {
    "name": "search_conversation",
    "description": "Search the original conversation.",
    "input_schema": {
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
    },
}
QUESTION: list[MessageParam] = [{"role": "user", "content": "Which port does staging use?"}]


def fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def with_fixture_ids(reply: dict[str, Any], name: str) -> dict[str, Any]:
    """`reply` with its message id and tool call ids replaced the way the fixtures replace them."""
    calls = iter(range(1, len(reply["content"]) + 1))
    content = [
        {**block, "id": f"toolu_fixture_{name}_{next(calls)}"}
        if block["type"] == "tool_use"
        else block
        for block in reply["content"]
    ]
    return {**reply, "id": f"msg_fixture_{name}", "content": content}


# The saved replies.


def test_fixtures_are_listed() -> None:
    assert sorted(path.stem for path in FIXTURES.glob("*.json")) == sorted(
        [*REAL_REPLIES, *HAND_WRITTEN]
    )


def test_real_fixtures_match_the_pilot_traces() -> None:
    wanted = {where: name for name, (where, _) in REAL_REPLIES.items()}
    found: dict[str, dict[str, Any]] = {}
    with gzip.open(PILOT_TRACES, "rt") as lines:
        for line in lines:
            trace = json.loads(line)
            where = (trace["arm"], trace["case_id"], trace["cycle"], trace["question_key"])
            if where in wanted:
                name = wanted[where]
                found[name] = with_fixture_ids(trace["replies"][REAL_REPLIES[name][1]], name)
    assert found.keys() == REAL_REPLIES.keys()
    for name, reply in found.items():
        assert fixture(name) == reply, name


@pytest.mark.parametrize("name", [*REAL_REPLIES, *HAND_WRITTEN])
def test_fixtures_hold_bodies_without_ids(name: str) -> None:
    text = (FIXTURES / f"{name}.json").read_text()
    assert "request_id" not in text
    assert "req_" not in text
    assert "msg_01" not in text
    assert "toolu_01" not in text
    assert "organization" not in text
    body = fixture(name)
    if body["type"] == "message":
        assert body["id"] == f"msg_fixture_{name}"
        for block in body["content"]:
            if block["type"] == "tool_use":
                assert block["id"].startswith(f"toolu_fixture_{name}_")
    else:
        assert body.keys() == {"type", "error"}


# The fake model.


def test_fake_text_reply() -> None:
    model = FakeModel([text_reply('{"answer": "B"}', Usage(10, 0, 5, 3))])
    reply = model.complete("system", QUESTION, [SEARCH], "high", cache_breakpoints=[0])
    assert reply.stop_reason == "end_turn"
    assert reply.text == '{"answer": "B"}'
    assert reply.tool_calls == []
    assert reply.usage == Usage(input=10, cache_write=0, cache_read=5, output=3)
    assert reply.raw["content"] == [{"type": "text", "text": '{"answer": "B"}'}]
    [request] = model.requests
    assert (request.system, request.messages, request.tools) == ("system", QUESTION, [SEARCH])
    assert (request.effort, request.cache_breakpoints) == ("high", [0])


def test_fake_tool_call() -> None:
    model = FakeModel([tool_call_reply("search", {"query": "staging port"}, call_id="toolu_1")])
    reply = model.complete("system", QUESTION, [SEARCH], "high")
    assert reply.stop_reason == "tool_use"
    [call] = reply.tool_calls
    assert (call.id, call.name, call.input) == ("toolu_1", "search", {"query": "staging port"})
    assert reply.text == ""


def test_fake_refusal() -> None:
    reply = FakeModel([refusal_reply("cyber")]).complete("system", QUESTION, [], "high")
    assert reply.stop_reason == "refusal"
    assert reply.content == []
    assert reply.raw["stop_details"]["category"] == "cyber"


def test_fake_replays_in_order_and_runs_out() -> None:
    model = FakeModel([tool_call_reply("search", {"query": "port"}), text_reply("done")])
    first = model.complete("system", QUESTION, [SEARCH], "high")
    second = model.complete("system", QUESTION, [SEARCH], "high")
    assert [first.stop_reason, second.stop_reason] == ["tool_use", "end_turn"]
    with pytest.raises(ScriptExhaustedError):
        model.complete("system", QUESTION, [SEARCH], "high")


def test_both_models_satisfy_the_protocol() -> None:
    models: list[Model] = [FakeModel([]), anthropic_model()[0]]
    assert [m.name for m in models] == ["fake", "claude-haiku-5-5"]


# The Anthropic client, over an in-memory transport.


def offline_token(*, force_refresh: bool = False) -> AccessToken:
    return AccessToken("offline")


Responder = Callable[[httpx2.Request], httpx2.Response]


def respond(status: int, name: str, headers: dict[str, str] | None = None) -> Responder:
    return lambda request: httpx2.Response(status, json=fixture(name), headers=headers)


class Recorder:
    """Answers each request with the next responder and keeps every request body."""

    def __init__(self, responders: list[Responder]) -> None:
        self.responders = responders
        self.bodies: list[dict[str, Any]] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.bodies.append(json.loads(request.content))
        return self.responders[len(self.bodies) - 1](request)


def client(recorder: Recorder) -> anthropic.Anthropic:
    """A real SDK client whose HTTP requests go to `recorder` instead of the network."""
    return anthropic.Anthropic(
        credentials=offline_token,
        base_url="https://api.invalid",
        http_client=httpx2.Client(transport=httpx2.MockTransport(recorder)),
    )


def anthropic_model(*responders: Responder) -> tuple[AnthropicModel, Recorder, list[float]]:
    recorder = Recorder(list(responders))
    sleeps: list[float] = []
    model = AnthropicModel(
        "claude-haiku-5-5", max_tokens=1000, client=client(recorder), sleep=sleeps.append
    )
    return model, recorder, sleeps


def test_request_body() -> None:
    model, recorder, _ = anthropic_model(respond(200, "text"))
    model.complete("Answer in JSON.", QUESTION, [SEARCH], "high")
    [body] = recorder.bodies
    assert body == {
        "model": "claude-haiku-5-5",
        "max_tokens": 1000,
        "system": "Answer in JSON.",
        "messages": QUESTION,
        "tools": [SEARCH],
        "tool_choice": {"type": "auto"},
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": "high"},
    }


def test_tool_choice_and_output_schema_reach_the_request() -> None:
    schema = {"type": "object", "properties": {"Q1": {"type": "string"}}, "required": ["Q1"]}
    model, recorder, _ = anthropic_model(respond(200, "text"))
    model.complete(
        "Answer in JSON.",
        QUESTION,
        [SEARCH],
        "high",
        tool_choice={"type": "none"},
        output_schema=schema,
    )
    [body] = recorder.bodies
    assert body["tool_choice"] == {"type": "none"}
    assert body["output_config"] == {
        "effort": "high",
        "format": {"type": "json_schema", "schema": schema},
    }


def test_fake_records_tool_choice_and_output_schema() -> None:
    schema = {"type": "object"}
    model = FakeModel([text_reply("{}")])
    model.complete(
        "system", QUESTION, [SEARCH], "high", tool_choice={"type": "none"}, output_schema=schema
    )
    [request] = model.requests
    assert (request.tool_choice, request.output_schema) == ({"type": "none"}, schema)


def test_request_without_tools_offers_none() -> None:
    model, recorder, _ = anthropic_model(respond(200, "text"))
    model.complete("Answer in JSON.", QUESTION, [], "medium")
    [body] = recorder.bodies
    assert "tools" not in body
    assert "tool_choice" not in body
    assert body["output_config"] == {"effort": "medium"}


def test_text_reply() -> None:
    model, _, _ = anthropic_model(respond(200, "text"))
    reply = model.complete("system", QUESTION, [SEARCH], "high")
    assert reply.stop_reason == "end_turn"
    assert reply.text == '{"Q1": "G"}'
    assert reply.usage == Usage(input=145, cache_write=0, cache_read=49966, output=65)
    assert reply.raw == fixture("text")


def test_tool_call_and_thinking_sent_back_unchanged() -> None:
    model, recorder, _ = anthropic_model(respond(200, "tool_use"), respond(200, "text"))
    reply = model.complete("system", QUESTION, [SEARCH], "high")
    assert reply.stop_reason == "tool_use"
    [call] = reply.tool_calls
    assert (call.name, call.input) == ("search_conversation", {"query": "deploy freeze"})

    follow_up: list[MessageParam] = [
        *QUESTION,
        {"role": "assistant", "content": reply.content},
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": call.id, "content": "port 5433"}],
        },
    ]
    model.complete("system", follow_up, [SEARCH], "high")
    sent_back = recorder.bodies[1]["messages"][1]["content"]
    assert sent_back == fixture("tool_use")["content"]


def test_parallel_tool_calls_keep_their_order() -> None:
    model, _, _ = anthropic_model(respond(200, "tool_use_parallel"))
    reply = model.complete("system", QUESTION, [SEARCH], "high")
    assert reply.stop_reason == "tool_use"
    assert [(call.id, call.input) for call in reply.tool_calls] == [
        ("toolu_fixture_tool_use_parallel_1", {"query": "postmortem"}),
        ("toolu_fixture_tool_use_parallel_2", {"query": "INC-44681"}),
    ]
    assert reply.text == ""


def test_refusal_is_a_stop_reason() -> None:
    model, _, _ = anthropic_model(respond(200, "refusal"))
    reply = model.complete("system", QUESTION, [], "high")
    assert reply.stop_reason == "refusal"
    assert reply.content == []
    assert reply.raw["stop_details"]["category"] == "cyber"


def test_rate_limit_waits_for_retry_after() -> None:
    model, recorder, sleeps = anthropic_model(
        respond(429, "rate_limit_error", {"retry-after": "7"}), respond(200, "text")
    )
    assert model.complete("system", QUESTION, [], "high").stop_reason == "end_turn"
    assert len(recorder.bodies) == 2
    assert sleeps == [7.0]


def test_server_errors_back_off() -> None:
    model, recorder, sleeps = anthropic_model(
        respond(529, "overloaded_error"), respond(500, "overloaded_error"), respond(200, "text")
    )
    assert model.complete("system", QUESTION, [], "high").stop_reason == "end_turn"
    assert len(recorder.bodies) == 3
    assert sleeps == [2.0, 4.0]


def test_gateway_timeout_is_not_retried() -> None:
    # A 504 may come after the request ran and was billed, so it is not sent again.
    model, recorder, sleeps = anthropic_model(
        respond(504, "overloaded_error"), respond(200, "text")
    )
    with pytest.raises(anthropic.InternalServerError):
        model.complete("system", QUESTION, [], "high")
    assert len(recorder.bodies) == 1
    assert sleeps == []


def test_retry_after_is_capped_and_read_in_milliseconds() -> None:
    model, _, sleeps = anthropic_model(
        respond(429, "rate_limit_error", {"retry-after": "3600"}),
        respond(429, "rate_limit_error", {"retry-after-ms": "1500", "retry-after": "2"}),
        respond(200, "text"),
    )
    model.complete("system", QUESTION, [], "high")
    assert sleeps == [60.0, 1.5]


def test_dropped_connection_is_not_retried() -> None:
    # A request that timed out may still have run and been billed, so it is not sent again.
    def drop(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("connection reset", request=request)

    model, recorder, sleeps = anthropic_model(drop)
    with pytest.raises(anthropic.APIConnectionError):
        model.complete("system", QUESTION, [], "high")
    assert len(recorder.bodies) == 1
    assert sleeps == []


def test_retries_give_up_after_max_attempts() -> None:
    model, recorder, sleeps = anthropic_model(*[respond(429, "rate_limit_error")] * 6)
    with pytest.raises(anthropic.RateLimitError):
        model.complete("system", QUESTION, [], "high")
    assert len(recorder.bodies) == 6
    assert sleeps == [2.0, 4.0, 8.0, 16.0, 32.0]


def test_client_errors_are_not_retried() -> None:
    model, recorder, sleeps = anthropic_model(respond(400, "invalid_request_error"))
    with pytest.raises(anthropic.BadRequestError):
        model.complete("system", QUESTION, [], "high")
    assert len(recorder.bodies) == 1
    assert sleeps == []


def test_cache_breakpoints_reach_the_request() -> None:
    model, recorder, _ = anthropic_model(respond(200, "text"))
    messages: list[MessageParam] = [
        {"role": "user", "content": "the whole conversation"},
        {"role": "assistant", "content": "Ready."},
        {"role": "user", "content": "Which port does staging use?"},
    ]
    model.complete("system", messages, [], "high", cache_breakpoints=[0])
    sent = recorder.bodies[0]["messages"]
    assert sent[0]["content"] == [
        {"type": "text", "text": "the whole conversation", "cache_control": {"type": "ephemeral"}}
    ]
    assert sent[1:] == messages[1:]


def test_cache_breakpoint_marks_the_last_block_only() -> None:
    messages: list[MessageParam] = [
        {
            "role": "user",
            "content": [{"type": "text", "text": "one"}, {"type": "text", "text": "two"}],
        }
    ]
    [marked] = with_cache_breakpoints(messages, [0])
    assert marked["content"] == [
        {"type": "text", "text": "one"},
        {"type": "text", "text": "two", "cache_control": {"type": "ephemeral"}},
    ]
    assert messages[0]["content"] == [
        {"type": "text", "text": "one"},
        {"type": "text", "text": "two"},
    ]


def test_cache_breakpoint_on_a_reply_sent_back() -> None:
    reply = text_reply("Ready.")
    messages: list[MessageParam] = [*QUESTION, {"role": "assistant", "content": reply.content}]
    marked = with_cache_breakpoints(messages, [1])
    assert marked[1]["content"] == [
        {"type": "text", "text": "Ready.", "cache_control": {"type": "ephemeral"}}
    ]


@pytest.mark.parametrize("index", [-1, 1])
def test_cache_breakpoint_must_name_a_message(index: int) -> None:
    with pytest.raises(IndexError):
        with_cache_breakpoints(QUESTION, [index])


def test_fake_rejects_breakpoints_the_client_would() -> None:
    model = FakeModel([text_reply("unused")])
    with pytest.raises(IndexError):
        model.complete("system", QUESTION, [], "high", cache_breakpoints=[3])


def test_at_most_four_cache_breakpoints() -> None:
    messages: list[MessageParam] = [{"role": "user", "content": str(i)} for i in range(5)]
    assert len(with_cache_breakpoints(messages, [0, 1, 2, 3])) == 5
    with pytest.raises(ValueError, match="at most 4"):
        with_cache_breakpoints(messages, [0, 1, 2, 3, 4])
