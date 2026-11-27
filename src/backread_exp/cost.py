"""Prices, the spend ledger, hard caps and the cost estimator.

Every paid call goes through a `SpendGuard`:

    guard = SpendGuard(run_id, max_usd=args.max_usd)
    with guard.paid_call(model_name, prompt_tokens=..., max_output_tokens=...) as call:
        reply = model.complete(...)
        call.record(reply.usage)

`paid_call` refuses the call before it is made if its worst case would take the run past its
`--max-usd` or the project past `PROJECT_CAP_USD`. `record` prices the call's real usage and
appends one line to `results/ledger.jsonl`. No guard can be built while the `plan-frozen` tag is
missing, so no paid call can be made before the plan is frozen.

The project cap is a constant here and nothing takes it as a parameter: raising it is a code
change, visible in a diff.

One paid run at a time: a guard reads the ledger once, when it is built, and keeps its totals in
memory after that. Calls made from several threads of one run are safe.
"""

import argparse
import json
import math
import os
import subprocess
import threading
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import ClassVar, Protocol

from anthropic import BaseModel
from anthropic.types import MessageParam, ToolParam
from compactbench.providers import CompletionRequest, CompletionResponse, Provider
from compactbench.providers.anthropic import MIN_MAX_TOKENS as ANTHROPIC_MIN_MAX_TOKENS

from backread_exp.model import Effort, Model, Reply

PROJECT_CAP_USD = 100.0
"""Total spend allowed over the whole project, every run included."""

REPO_ROOT = Path(__file__).resolve().parents[2]
LEDGER_PATH = REPO_ROOT / "results" / "ledger.jsonl"
PLAN_FROZEN_TAG = "plan-frozen"


# Prices.

PRICES_AS_OF = "2026-11-25"
PRICES_SOURCE = "https://platform.claude.com/docs/en/about-claude/pricing"


@dataclass(frozen=True, slots=True)
class Price:
    """US dollars per million tokens, standard (not batch) first-party API rates."""

    input: float
    cache_write: float
    """Writing to the 5-minute cache, the only cache lifetime the experiment uses."""
    cache_read: float
    output: float


@dataclass(frozen=True, slots=True)
class PriceTiers:
    """A model's prices, which may depend on how long the prompt is."""

    standard: Price
    long: Price | None = None
    """Prices for a prompt over `long_above` tokens, for models priced by prompt length."""
    long_above: int | None = None

    def for_prompt(self, prompt_tokens: int) -> Price:
        if (
            self.long is not None
            and self.long_above is not None
            and prompt_tokens > self.long_above
        ):
            return self.long
        return self.standard


PRICES: dict[str, PriceTiers] = {
    # Haiku 5.5 is priced by prompt length. The prompt counts every input token, cache reads and
    # writes included, and a request over the threshold pays the higher prices for all of it.
    "claude-haiku-5-5": PriceTiers(
        standard=Price(input=0.10, cache_write=0.125, cache_read=0.01, output=0.50),
        long=Price(input=0.50, cache_write=0.625, cache_read=0.05, output=2.50),
        long_above=100_000,
    ),
    "claude-sonnet-5-5": PriceTiers(
        standard=Price(input=2.00, cache_write=2.50, cache_read=0.10, output=10.00),
    ),
}


class TokenUsage(Protocol):
    """Tokens one request used, split the way they are priced (the shape of `model.Usage`)."""

    @property
    def input(self) -> int | float:
        """Input tokens read neither from nor into the cache."""
        ...

    @property
    def cache_write(self) -> int | float: ...

    @property
    def cache_read(self) -> int | float: ...

    @property
    def output(self) -> int | float:
        """Output tokens, thinking included."""
        ...


@dataclass(frozen=True, slots=True)
class Tokens:
    """A plain `TokenUsage`, for estimates."""

    input: float = 0
    cache_write: float = 0
    cache_read: float = 0
    output: float = 0


def prices_for(model: str) -> PriceTiers:
    """The model's prices. A model with no prices can't be paid for, so it is refused."""
    try:
        return PRICES[model]
    except KeyError:
        raise UnpricedModelError(f"no prices for {model!r}; add them to PRICES first") from None


def prompt_tokens(usage: TokenUsage) -> float:
    """The request's prompt length as pricing counts it: every input token, cached or not."""
    return usage.input + usage.cache_write + usage.cache_read


def cost_usd(model: str, usage: TokenUsage) -> float:
    """What one request cost, in US dollars."""
    price = prices_for(model).for_prompt(math.ceil(prompt_tokens(usage)))
    per_million = (
        usage.input * price.input
        + usage.cache_write * price.cache_write
        + usage.cache_read * price.cache_read
        + usage.output * price.output
    )
    return per_million / 1_000_000


def worst_case_usd(model: str, *, prompt_tokens: int, max_output_tokens: int) -> float:
    """The most one request can cost: every prompt token at the dearest input rate, and the full
    output allowance.

    `prompt_tokens` must be an upper bound on the request's prompt. The request body's length in
    bytes is a safe one when nothing better is known.
    """
    price = prices_for(model).for_prompt(prompt_tokens)
    dearest_input = max(price.input, price.cache_write, price.cache_read)
    return (prompt_tokens * dearest_input + max_output_tokens * price.output) / 1_000_000


# The ledger.


@dataclass(frozen=True, slots=True)
class LedgerEntry:
    """One paid call. Holds no headers, ids or account details: only what the call used and cost."""

    time: str
    run_id: str
    model: str
    input_tokens: int
    cache_write_tokens: int
    cache_read_tokens: int
    output_tokens: int
    usd: float
    upper_bound: bool = False
    """True when the call failed after it may have been billed, so its real usage is unknown and
    the line counts the call's worst case instead. Token fields are then zero."""


class Ledger:
    """The append-only file of every paid call, one JSON object per line."""

    def __init__(self, path: Path = LEDGER_PATH) -> None:
        self.path = path

    def entries(self) -> list[LedgerEntry]:
        """Every entry so far. A line that doesn't parse stops everything: spend can't be known."""
        if not self.path.exists():
            return []
        entries: list[LedgerEntry] = []
        for number, line in enumerate(self.path.read_text().splitlines(), start=1):
            try:
                entries.append(LedgerEntry(**json.loads(line)))
            except (json.JSONDecodeError, TypeError) as error:
                raise LedgerError(f"{self.path}:{number} is not a ledger entry: {error}") from None
        return entries

    def append(self, entry: LedgerEntry) -> None:
        """Add one entry as one whole line, flushed to disk before returning."""
        line = json.dumps(asdict(entry), separators=(",", ":")) + "\n"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as file:
            file.write(line)
            file.flush()
            os.fsync(file.fileno())


# The guard.


class SpendError(Exception):
    """A paid call was refused."""


class SpendCapError(SpendError):
    """The call's worst case would go past the run's cap or the project's."""


class PlanNotFrozenError(SpendError):
    """The `plan-frozen` tag is missing, so no paid call is allowed."""


class UnpricedModelError(SpendError):
    """The model has no entry in `PRICES`."""


class LedgerError(SpendError):
    """The ledger can't be read, so project spend is unknown."""


def plan_is_frozen(repo: Path = REPO_ROOT) -> bool:
    """Whether the repository has the `plan-frozen` tag."""
    tag = f"refs/tags/{PLAN_FROZEN_TAG}"
    result = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", tag],
        capture_output=True,
        check=False,
        env=git_env(),
    )
    return result.returncode == 0


def git_env() -> dict[str, str]:
    """The environment without `GIT_*` variables, so `git -C <repo>` looks only at `repo`.

    Git hooks export `GIT_DIR` and friends, which would otherwise point every git command at
    the repository running the hook.
    """
    return {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}


REQUEST_OVERHEAD_TOKENS = 1_000
"""Tokens a request may carry beyond its text: message framing and the API's tool-use prompt."""


def prompt_tokens_upper_bound(*parts: str) -> int:
    """An upper bound on the prompt tokens of a request made of `parts`.

    No token is shorter than one byte, so the UTF-8 length bounds the token count. It
    overestimates several times over; it only decides whether a call may start.
    """
    return sum(len(part.encode()) for part in parts) + REQUEST_OVERHEAD_TOKENS


class SpendGuard:
    """Prices, logs and caps every paid call of one run."""

    def __init__(
        self,
        run_id: str,
        *,
        max_usd: float,
        ledger: Ledger | None = None,
        repo: Path = REPO_ROOT,
    ) -> None:
        if not plan_is_frozen(repo):
            raise PlanNotFrozenError(
                f"no {PLAN_FROZEN_TAG!r} tag in {repo}: paid calls start once PLAN.md is frozen"
            )
        _check_max_usd(max_usd)
        self.run_id = run_id
        self.max_usd = max_usd
        self.ledger = ledger or Ledger()
        entries = self.ledger.entries()
        self._project_spent = sum(entry.usd for entry in entries)
        self._run_spent = sum(entry.usd for entry in entries if entry.run_id == run_id)
        self._reserved = 0.0
        self._lock = threading.Lock()

    @property
    def project_spent(self) -> float:
        """Recorded spend over the whole project, this run included."""
        return self._project_spent

    @property
    def run_spent(self) -> float:
        """Recorded spend under this run id, earlier attempts at the same run included."""
        return self._run_spent

    @contextmanager
    def paid_call(
        self, model: str, *, prompt_tokens: int, max_output_tokens: int
    ) -> Generator["PaidCall"]:
        """Allow one call, or raise `SpendCapError` before it is made.

        The call's worst case is held against both caps until it is recorded, so calls in
        flight at the same time can't overshoot together. A call that returns must be recorded
        with its usage. A call that raises before it is recorded may still have been billed (a
        timeout, or a refusal a wrapper turned into an error), so its worst case is recorded as
        an upper bound and the error re-raised. Keep the block to the model call alone.
        """
        worst = worst_case_usd(
            model, prompt_tokens=prompt_tokens, max_output_tokens=max_output_tokens
        )
        with self._lock:
            if self._project_spent + self._reserved + worst > PROJECT_CAP_USD:
                raise SpendCapError(
                    f"project cap: ${self._project_spent:.4f} spent, ${self._reserved:.4f} in "
                    f"flight, next call up to ${worst:.4f}, cap ${PROJECT_CAP_USD:.2f}"
                )
            if self._run_spent + self._reserved + worst > self.max_usd:
                raise SpendCapError(
                    f"run cap: ${self._run_spent:.4f} spent on {self.run_id!r}, "
                    f"${self._reserved:.4f} in flight, next call up to ${worst:.4f}, "
                    f"--max-usd {self.max_usd:.2f}"
                )
            self._reserved += worst
        call = PaidCall(self, model, worst)
        try:
            yield call
        except BaseException:
            if not call.recorded:
                self._append(call, None)
            raise
        finally:
            call.closed = True
        if not call.recorded:
            self._append(call, None)
            raise RuntimeError(f"a paid call to {model} returned without being recorded")

    def _append(self, call: "PaidCall", usage: TokenUsage | None) -> LedgerEntry:
        """Record `usage`, or the call's worst case when its usage is unknown."""
        if usage is None:
            usd, tokens, upper_bound = call.worst_usd, (0, 0, 0, 0), True
        else:
            usd = cost_usd(call.model, usage)
            tokens = (usage.input, usage.cache_write, usage.cache_read, usage.output)
            upper_bound = False
        entry = LedgerEntry(
            datetime.now(UTC).isoformat(timespec="seconds"),
            self.run_id,
            call.model,
            *(int(count) for count in tokens),
            usd=usd,
            upper_bound=upper_bound,
        )
        with self._lock:
            self.ledger.append(entry)
            self._reserved -= call.worst_usd
            self._project_spent += usd
            self._run_spent += usd
        call.recorded = True
        return entry


class PaidCall:
    """One allowed call, waiting for its usage."""

    def __init__(self, guard: SpendGuard, model: str, worst_usd: float) -> None:
        self._guard = guard
        self.model = model
        self.worst_usd = worst_usd
        self.recorded = False
        self.closed = False

    def record(self, usage: TokenUsage) -> LedgerEntry:
        """Price the call's real usage and append it to the ledger."""
        if self.recorded or self.closed:
            raise RuntimeError("record a call once, inside its `paid_call` block")
        return self._guard._append(self, usage)  # pyright: ignore[reportPrivateUsage]


class GuardedModel:
    """A `Model` whose every call goes through a `SpendGuard`. The reader's paid calls use it.

    `max_output_tokens` must be the inner model's `max_tokens`.
    """

    def __init__(self, inner: Model, guard: SpendGuard, *, max_output_tokens: int) -> None:
        self.inner = inner
        self.guard = guard
        self.max_output_tokens = max_output_tokens

    @property
    def name(self) -> str:
        return self.inner.name

    def complete(
        self,
        system: str,
        messages: Sequence[MessageParam],
        tools: Sequence[ToolParam],
        effort: Effort,
        cache_breakpoints: Sequence[int] = (),
    ) -> Reply:
        request = json.dumps([list(messages), list(tools)], default=_block_dict)
        bound = prompt_tokens_upper_bound(system, request)
        with self.guard.paid_call(
            self.name, prompt_tokens=bound, max_output_tokens=self.max_output_tokens
        ) as call:
            reply = self.inner.complete(system, messages, tools, effort, cache_breakpoints)
            call.record(reply.usage)
        return reply


def _block_dict(block: object) -> object:
    """SDK blocks taken from a `Reply` serialise as the dicts the API is sent."""
    if isinstance(block, BaseModel):
        return block.to_dict()
    raise TypeError(f"can't size a {type(block).__name__} in a request")


class GuardedProvider(Provider):
    """A CompactBench `Provider` whose every call goes through a `SpendGuard`.

    Memory production calls the model through CompactBench's providers, not `Model`, so its
    paid calls use this.
    """

    key: ClassVar[str] = "guarded"

    def __init__(self, inner: Provider, guard: SpendGuard) -> None:
        self.inner = inner
        self.guard = guard

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        schema = json.dumps(request.json_schema) if request.json_schema is not None else ""
        bound = prompt_tokens_upper_bound(
            request.system or "", request.cached_prefix or "", request.prompt, schema
        )
        # CompactBench's Anthropic provider raises a smaller cap to this.
        max_output = max(request.max_tokens, ANTHROPIC_MIN_MAX_TOKENS)
        with self.guard.paid_call(
            request.model, prompt_tokens=bound, max_output_tokens=max_output
        ) as call:
            response = await self.inner.complete(request)
            # CompactBench's Anthropic provider reports the uncached input as `prompt_tokens` and
            # the cache counts in `raw`.
            call.record(
                Tokens(
                    input=response.prompt_tokens,
                    cache_write=int(response.raw.get("cache_creation_input_tokens") or 0),
                    cache_read=int(response.raw.get("cache_read_input_tokens") or 0),
                    output=response.completion_tokens,
                )
            )
        return response


# The run cap on the command line.


def add_max_usd_argument(parser: argparse.ArgumentParser) -> None:
    """Add the required `--max-usd` every paid command takes. It caps the run, never the project."""
    parser.add_argument(
        "--max-usd",
        type=_max_usd,
        required=True,
        help=f"hard spend cap for this run in US dollars (the project cap, ${PROJECT_CAP_USD:.0f}, "
        "also applies)",
    )


def _max_usd(text: str) -> float:
    try:
        value = float(text)
        _check_max_usd(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from None
    return value


def _check_max_usd(value: float) -> None:
    if not (math.isfinite(value) and value > 0):
        raise ValueError(f"--max-usd must be a positive number of dollars, not {value}")


# The estimator.

ARMS = ("floor", "summary", "summary-big", "search", "search-nudged", "ceiling")


@dataclass(frozen=True, slots=True)
class Assumptions:
    """Rough sizes for estimating a run before anything is measured. The pilot replaces them.

    Conversation and memory sizes are given in `cl100k_base` tokens, as CompactBench counts
    them; `tokenizer_ratio` converts them to the reader's tokens.
    """

    tokenizer_ratio: float = 1.3
    """Reader tokens per `cl100k_base` token. Haiku 5.5's tokenizer counts more than older ones."""
    fixed_prompt: int = 400
    """System prompt, question and answer instruction."""
    tool_definition: int = 300
    """The search tool's definition, plus the API's tool-use system prompt."""
    output_per_request: int = 800
    """Thinking and answer, at the main run's effort."""
    search_result: int = 550
    """One search call and its result: at most 1,600 characters of snippets, plus overhead."""
    searches: int = 1
    """Searches per question in `search`, where the reader is told only that the tool exists."""
    searches_nudged: int = 2
    """Searches per question in `search-nudged`."""
    questions_per_cache_prefix: int = 19
    """`ceiling` questions sharing one cached conversation: the first writes it, the rest read."""

    def searches_in(self, arm: str) -> int:
        return {"search": self.searches, "search-nudged": self.searches_nudged}.get(arm, 0)


MEMORY_TOKENS = {"summary": 1024, "summary-big": 4096, "search": 1024, "search-nudged": 1024}
"""The memory each arm shows, at its full budget."""


def assumed_question(
    arm: str, *, conversation_tokens: int, assumptions: Assumptions | None = None
) -> list[Tokens]:
    """The requests one question is assumed to take in `arm`, with their tokens.

    `conversation_tokens` is the conversation so far in `cl100k_base` tokens; only `ceiling`
    shows it.
    """
    if arm not in ARMS:
        raise ValueError(f"unknown arm {arm!r}; arms are {', '.join(ARMS)}")
    a = assumptions or Assumptions()
    ratio = a.tokenizer_ratio
    output = a.output_per_request
    if arm == "ceiling":
        conversation = conversation_tokens * ratio
        share = 1 / a.questions_per_cache_prefix
        return [
            Tokens(
                input=a.fixed_prompt,
                cache_write=conversation * share,
                cache_read=conversation * (1 - share),
                output=output,
            )
        ]
    base = a.fixed_prompt + MEMORY_TOKENS.get(arm, 0) * ratio
    searches = a.searches_in(arm)
    if searches == 0:
        return [Tokens(input=base, output=output)]
    # Each request in the tool loop resends the prompt, plus every earlier reply and search result.
    first = base + a.tool_definition
    return [
        Tokens(input=first + turn * (output + a.search_result), output=output)
        for turn in range(searches + 1)
    ]


@dataclass(frozen=True, slots=True)
class Estimate:
    """Expected tokens and dollars."""

    requests: float
    input: float
    cache_write: float
    cache_read: float
    output: float
    usd: float


def estimate(model: str, requests: Sequence[TokenUsage], *, times: float = 1) -> Estimate:
    """Price `requests`, repeated `times` over.

    Before the pilot: `estimate(model, assumed_question(arm, ...), times=questions)`. After it:
    the pilot's measured requests for an arm, with `times` scaling the pilot's questions up to
    the run's. Each request is priced on its own, so a long prompt pays its higher tier.
    """
    return Estimate(
        requests=len(requests) * times,
        input=sum(r.input for r in requests) * times,
        cache_write=sum(r.cache_write for r in requests) * times,
        cache_read=sum(r.cache_read for r in requests) * times,
        output=sum(r.output for r in requests) * times,
        usd=sum(cost_usd(model, r) for r in requests) * times,
    )
