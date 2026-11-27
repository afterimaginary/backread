"""The model interface: the scripted fake model, and the Anthropic client against saved responses.

The client tests run the real SDK over an in-memory HTTP transport, so they check the request
body the SDK would send and how it parses replies and errors, without touching the network.
"""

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

FIXTURES = Path(__file__).parent / "fixtures" / "anthropic"

SEARCH: ToolParam = {
    "name": "search",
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
    assert reply.text == '{"answer": "B"}'
    assert reply.usage == Usage(input=412, cache_write=0, cache_read=61234, output=87)
    assert reply.raw["id"] == fixture("text")["id"]


def test_tool_call_and_thinking_sent_back_unchanged() -> None:
    model, recorder, _ = anthropic_model(respond(200, "tool_use"), respond(200, "text"))
    reply = model.complete("system", QUESTION, [SEARCH], "high")
    assert reply.stop_reason == "tool_use"
    [call] = reply.tool_calls
    assert (call.name, call.input) == ("search", {"query": "staging database port"})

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
