"""The model interface, the scripted fake model and the Anthropic client.

Every reader call in the experiment goes through `Model.complete`. `FakeModel` replays scripted
replies so the harness runs offline; `AnthropicModel` calls the API. Memories are produced
through CompactBench's own provider instead (see `backread_exp.compact`).
Both build their `Reply` from a message in the API's response shape, so the fake and the real
client hand the rest of the harness the same objects.
"""

import hashlib
import itertools
import json
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, cast

import anthropic
from anthropic import BaseModel, Omit, omit
from anthropic.types import (
    ContentBlock,
    Message,
    MessageParam,
    OutputConfigParam,
    StopReason,
    TextBlock,
    ToolChoiceParam,
    ToolParam,
    ToolUseBlock,
)

Effort = Literal["low", "medium", "high", "xhigh", "max"]

MAX_CACHE_BREAKPOINTS = 4
"""The API's limit on `cache_control` breakpoints per request."""


@dataclass(frozen=True)
class Usage:
    """Tokens one request used, split the way they are priced."""

    input: int
    """Input tokens read neither from nor into the cache."""
    cache_write: int
    cache_read: int
    output: int
    """Output tokens, thinking included."""


@dataclass(frozen=True)
class Reply:
    """One model reply."""

    content: list[ContentBlock]
    """The reply's blocks, to be sent back unchanged as the next assistant turn."""
    stop_reason: StopReason
    """Why the reply ended. A refusal is `"refusal"`, not an exception."""
    usage: Usage
    raw: dict[str, Any]
    """The whole reply as the API returned it, saved so every score can be re-checked."""

    @property
    def text(self) -> str:
        """The reply's text blocks, joined."""
        return "".join(block.text for block in self.content if isinstance(block, TextBlock))

    @property
    def tool_calls(self) -> list[ToolUseBlock]:
        return [block for block in self.content if isinstance(block, ToolUseBlock)]


class Model(Protocol):
    """Anything that answers one request. Implemented by `FakeModel` and `AnthropicModel`."""

    @property
    def name(self) -> str: ...

    def complete(
        self,
        system: str,
        messages: Sequence[MessageParam],
        tools: Sequence[ToolParam],
        effort: Effort,
        cache_breakpoints: Sequence[int] = (),
        *,
        tool_choice: ToolChoiceParam | None = None,
        output_schema: Mapping[str, Any] | None = None,
    ) -> Reply:
        """Send one request.

        `cache_breakpoints` are indices into `messages`: the prompt up to and including each of
        those messages is cached, so later requests that share it read it from the cache.
        `tool_choice` defaults to auto when tools are offered. `output_schema` is a JSON Schema
        the reply's text must follow.
        """
        ...


def reply_from_message(message: Message) -> Reply:
    """Turn an API message into a `Reply`."""
    if message.stop_reason is None:
        raise ValueError(f"message {message.id} has no stop reason; was it streamed?")
    usage = message.usage
    return Reply(
        content=list(message.content),
        stop_reason=message.stop_reason,
        usage=Usage(
            input=usage.input_tokens,
            cache_write=usage.cache_creation_input_tokens or 0,
            cache_read=usage.cache_read_input_tokens or 0,
            output=usage.output_tokens,
        ),
        raw=message.to_dict(),
    )


# The fake model.


@dataclass(frozen=True)
class Request:
    """One call to `FakeModel.complete`, recorded so tests can check what was sent."""

    system: str
    messages: list[MessageParam]
    tools: list[ToolParam]
    effort: Effort
    cache_breakpoints: list[int]
    tool_choice: ToolChoiceParam | None = None
    output_schema: Mapping[str, Any] | None = None


class ScriptExhaustedError(AssertionError):
    """The fake model was called more times than it has scripted replies."""


@dataclass
class FakeModel:
    """Replays scripted replies in order and records every request."""

    script: list[Reply]
    name: str = "fake"
    requests: list[Request] = field(default_factory=list[Request])

    def complete(
        self,
        system: str,
        messages: Sequence[MessageParam],
        tools: Sequence[ToolParam],
        effort: Effort,
        cache_breakpoints: Sequence[int] = (),
        *,
        tool_choice: ToolChoiceParam | None = None,
        output_schema: Mapping[str, Any] | None = None,
    ) -> Reply:
        with_cache_breakpoints(messages, cache_breakpoints)  # reject what the real client would
        self.requests.append(
            Request(
                system,
                list(messages),
                list(tools),
                effort,
                list(cache_breakpoints),
                tool_choice,
                output_schema,
            )
        )
        if len(self.requests) > len(self.script):
            raise ScriptExhaustedError(
                f"request {len(self.requests)} but only {len(self.script)} scripted replies"
            )
        return self.script[len(self.requests) - 1]


def _scripted(
    content: list[dict[str, Any]],
    stop_reason: StopReason,
    usage: Usage,
    stop_details: dict[str, Any] | None = None,
) -> Reply:
    return reply_from_message(
        Message.model_validate(
            {
                "id": "msg_fake",
                "type": "message",
                "role": "assistant",
                "model": "fake",
                "content": content,
                "stop_reason": stop_reason,
                "stop_details": stop_details,
                "stop_sequence": None,
                "usage": {
                    "input_tokens": usage.input,
                    "cache_creation_input_tokens": usage.cache_write,
                    "cache_read_input_tokens": usage.cache_read,
                    "output_tokens": usage.output,
                },
            }
        )
    )


NO_USAGE = Usage(input=0, cache_write=0, cache_read=0, output=0)


def text_reply(text: str, usage: Usage = NO_USAGE) -> Reply:
    """A scripted reply that ends the turn with `text`."""
    return _scripted([{"type": "text", "text": text}], "end_turn", usage)


def tool_call_reply(
    name: str, tool_input: Mapping[str, Any], call_id: str = "toolu_fake", usage: Usage = NO_USAGE
) -> Reply:
    """A scripted reply that calls one tool."""
    block = {"type": "tool_use", "id": call_id, "name": name, "input": dict(tool_input)}
    return _scripted([block], "tool_use", usage)


def refusal_reply(category: str | None = None, usage: Usage = NO_USAGE) -> Reply:
    """A scripted reply the model declined to give."""
    details = {"type": "refusal", "category": category, "explanation": None}
    return _scripted([], "refusal", usage, stop_details=details)


FAKE_CHARS_PER_TOKEN = 3
"""How `AnsweringFake` turns characters into tokens: roughly a Claude tokenizer on English."""
FAKE_OUTPUT_TOKENS = 200
FAKE_QUERY = "decision owner"


class AnsweringFake:
    """A fake that answers any question without a script, for running a whole grid offline.

    Safe to share between threads. Offered a tool it may call, with no tool result in the
    conversation yet, it calls the first tool once with a fixed query. Otherwise it abstains in
    the shape the answer schema asks for: `NOT_STATED` for a string, `[]` for a list. Usage is
    counted from characters, `FAKE_CHARS_PER_TOKEN` to a token, and with cache breakpoints it
    acts like the API's cache: the first request with a given prefix writes it, every later one
    reads it, and the prefix includes the answer schema, as the API's does. So its traces show
    whether a run's requests would have shared their cache.
    """

    def __init__(self, name: str = "fake") -> None:
        self.name = name
        self.requests = 0
        self._cached: set[str] = set()
        self._call_ids = itertools.count(1)
        self._lock = threading.Lock()

    def complete(
        self,
        system: str,
        messages: Sequence[MessageParam],
        tools: Sequence[ToolParam],
        effort: Effort,
        cache_breakpoints: Sequence[int] = (),
        *,
        tool_choice: ToolChoiceParam | None = None,
        output_schema: Mapping[str, Any] | None = None,
    ) -> Reply:
        with_cache_breakpoints(messages, cache_breakpoints)  # reject what the real client would
        whole = system + _request_text(messages)
        prefix = (
            system + _request_text(messages[: max(cache_breakpoints) + 1])
            if cache_breakpoints
            else ""
        )
        prefix_tokens = len(prefix) // FAKE_CHARS_PER_TOKEN
        schema = json.dumps(output_schema, sort_keys=True)  # the API caches it with the prompt
        key = hashlib.sha256((schema + prefix).encode()).hexdigest()
        with self._lock:
            self.requests += 1
            cached = key in self._cached
            if prefix:
                self._cached.add(key)
            call_id = f"toolu_fake_{next(self._call_ids)}"
        usage = Usage(
            input=len(whole) // FAKE_CHARS_PER_TOKEN - prefix_tokens,
            cache_write=0 if cached else prefix_tokens,
            cache_read=prefix_tokens if cached else 0,
            output=FAKE_OUTPUT_TOKENS,
        )
        may_call = tools and (tool_choice or {"type": "auto"})["type"] != "none"
        if may_call and not _has_tool_result(messages):
            return tool_call_reply(tools[0]["name"], {"query": FAKE_QUERY}, call_id, usage)
        return text_reply(json.dumps({"Q1": _abstention(output_schema)}), usage)


def _request_text(messages: Sequence[MessageParam]) -> str:
    return json.dumps(list(messages), default=_block_param)


def _block_param(block: object) -> object:
    if isinstance(block, BaseModel):
        return block.to_dict()
    raise TypeError(f"can't serialise a {type(block).__name__}")


def _has_tool_result(messages: Sequence[MessageParam]) -> bool:
    return any(
        cast(Mapping[str, object], block).get("type") == "tool_result"
        for message in messages
        if not isinstance(message["content"], str)
        for block in cast(Iterable[object], message["content"])
        if isinstance(block, dict)
    )


def _abstention(output_schema: Mapping[str, Any] | None) -> object:
    """`[]` if the schema asks for a list under `Q1`, else `NOT_STATED`."""
    properties: Mapping[str, Any] = (output_schema or {}).get("properties", {})
    return [] if properties.get("Q1", {}).get("type") == "array" else "NOT_STATED"


# The Anthropic client.

RETRYABLE_ERRORS = (anthropic.RateLimitError, anthropic.InternalServerError)
"""429 and every 5xx (529 overloaded included). Everything else is raised at once."""


class AnthropicModel:
    """Calls one Claude model through the official SDK.

    Each request runs adaptive thinking, sends the effort (and the answer schema, when given) in
    `output_config`, and sets no sampling parameters. Credentials come from the
    environment or an `ant auth login` profile, resolved by the SDK. Refusals come back as a
    `Reply` with stop reason `"refusal"`; no fallback model is set, because a reply from another
    model would not measure the reader. Rate limits and server errors are retried here, with the
    SDK's own retries turned off so every attempt is counted in one place. Timeouts and dropped
    connections are not retried: a request that timed out may still have run and been billed.
    """

    def __init__(
        self,
        name: str,
        *,
        max_tokens: int = 16_000,
        max_attempts: int = 6,
        client: anthropic.Anthropic | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.name = name
        self.max_tokens = max_tokens
        self.max_attempts = max_attempts
        self._client = (client or anthropic.Anthropic()).with_options(max_retries=0)
        self._sleep = sleep

    def complete(
        self,
        system: str,
        messages: Sequence[MessageParam],
        tools: Sequence[ToolParam],
        effort: Effort,
        cache_breakpoints: Sequence[int] = (),
        *,
        tool_choice: ToolChoiceParam | None = None,
        output_schema: Mapping[str, Any] | None = None,
    ) -> Reply:
        tools_param: list[ToolParam] | Omit = list(tools) or omit
        choice: ToolChoiceParam | Omit = (tool_choice or {"type": "auto"}) if tools else omit
        output_config: OutputConfigParam = {"effort": effort}
        if output_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": dict(output_schema)}
        marked = with_cache_breakpoints(messages, cache_breakpoints)
        attempt = 1
        while True:
            try:
                message = self._client.messages.create(
                    model=self.name,
                    max_tokens=self.max_tokens,
                    system=system,
                    messages=marked,
                    tools=tools_param,
                    tool_choice=choice,
                    thinking={"type": "adaptive"},
                    output_config=output_config,
                )
            except RETRYABLE_ERRORS as error:
                # A 504 may come after the request ran and was billed, so it isn't sent again.
                if attempt >= self.max_attempts or error.status_code == 504:
                    raise
                self._sleep(retry_delay(error, attempt))
                attempt += 1
            else:
                return reply_from_message(message)


MAX_RETRY_DELAY = 60.0


def retry_delay(error: anthropic.APIStatusError, attempt: int) -> float:
    """Seconds to wait before retry `attempt`: what the server asks for, else 2, 4, 8... 60."""
    headers = error.response.headers
    for name, scale in (("retry-after-ms", 0.001), ("retry-after", 1.0)):
        value = headers.get(name)
        if value is not None:
            try:
                return min(max(0.0, float(value) * scale), MAX_RETRY_DELAY)
            except ValueError:
                pass
    return min(2.0**attempt, MAX_RETRY_DELAY)


def with_cache_breakpoints(
    messages: Sequence[MessageParam], breakpoints: Iterable[int]
) -> list[MessageParam]:
    """Copy `messages`, marking the last block of each breakpoint message for caching.

    Breakpoints are indices from 0. A message's last block may be a block param or an SDK block
    taken from a `Reply`.
    """
    marked = list(messages)
    indices = sorted(set(breakpoints))
    if len(indices) > MAX_CACHE_BREAKPOINTS:
        raise ValueError(f"at most {MAX_CACHE_BREAKPOINTS} cache breakpoints, got {len(indices)}")
    for index in indices:
        if not 0 <= index < len(marked):
            raise IndexError(f"cache breakpoint {index} is outside messages 0-{len(marked) - 1}")
        message = marked[index]
        content = message["content"]
        blocks: list[Any] = (
            [{"type": "text", "text": content}] if isinstance(content, str) else list(content)
        )
        if not blocks:
            raise ValueError(f"message {index} has no content to cache")
        last = blocks[-1]
        param = last.to_dict() if isinstance(last, BaseModel) else cast(Mapping[str, Any], last)
        blocks[-1] = {**param, "cache_control": {"type": "ephemeral"}}
        marked[index] = cast(MessageParam, {**message, "content": blocks})
    return marked
