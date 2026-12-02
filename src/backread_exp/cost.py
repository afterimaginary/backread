"""Prices, the spend ledger, hard caps and the cost estimator.

Every paid call goes through a `SpendGuard`:

    with SpendGuard(run_id, max_usd=args.max_usd) as guard:
        with guard.paid_call(model_name, prompt_tokens=..., max_output_tokens=...) as call:
            reply = model.complete(...)
            call.record(reply.usage)

`paid_call` refuses the call before it is made if its worst case would take the run past its
`--max-usd` or the project past `PROJECT_CAP_USD`. `record` prices the call's real usage and
appends one line to the ledger. No guard can be built unless the `plan-frozen` tag points at
`PLAN_FROZEN_AT`, so no paid call can be made before the plan is frozen or after the tag moves.
`GuardedModel` and `GuardedProvider` do this for the reader's calls and the compactor's.

Two bounds on a call's prompt are used. The project cap holds each call at a bound that can't be
exceeded, the request's UTF-8 length, so the project never passes it. The run cap holds it at a
closer bound, twice the request's `cl100k_base` count, since the byte length runs about three times
the real count and would refuse runs that fit easily. A call whose prompt or cost comes in over the
closer bound stops the guard, so at most the calls in flight can run past `--max-usd`, and only
when that bound was wrong. A call that fails after it may have been billed stops the guard too, so
no call starts after it. When a call would fit under the caps but for other calls still in
flight, the guarded wrappers wait for those to land instead of giving up.

The project cap is a constant here and nothing takes it as a parameter: raising it is a code
change, visible in a diff.

Each call is written to two ledgers. `results/ledger.jsonl.gz` in the checkout is the record that is
committed with a run's results. A second copy in the repository's shared git directory sees the
calls of every checkout and worktree on this machine, merged or not. Project spend counts every
entry found in either, once. A guard holds a lock in that shared directory for as long as it is
open, so only one paid run goes at a time on the machine. It reads the ledgers once, when it is
built. Threads within one run may share it.

The run cap counts the entries under the guard's run id, and only those made since `since` when
it is given. A grid run passes the time its run directory was created, so a resume counts every
earlier attempt in that directory, while spend under the same id by a run whose directory was
later moved aside (a superseded pilot) is left to that run.
"""

import argparse
import asyncio
import fcntl
import gzip
import json
import math
import os
import subprocess
import threading
import time
import uuid
import zlib
from collections.abc import Awaitable, Callable, Generator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import IO, Any, ClassVar, Self

import anthropic
from anthropic import BaseModel
from anthropic.types import MessageParam, ToolChoiceParam, ToolParam
from compactbench.providers import (
    AnthropicProvider,
    CompletionRequest,
    CompletionResponse,
    Provider,
)
from compactbench.providers.anthropic import MIN_MAX_TOKENS as ANTHROPIC_MIN_MAX_TOKENS
from compactbench.tokens import count_tokens

from backread_exp.compact import BUDGETS
from backread_exp.model import Effort, Model, Reply, Usage, retry_delay

PROJECT_CAP_USD = 100.0
"""Total spend allowed over the whole project, every run included."""

REPO_ROOT = Path(__file__).resolve().parents[2]
PLAN_FROZEN_TAG = "plan-frozen"
PLAN_FROZEN_AT = "7d799495057287e81d9ac082d4b90222d4555533"
"""The commit `plan-frozen` was made on. Matches `FROZEN_AT` in `scripts/check_plan_frozen.py`."""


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
class LongPrompt:
    """Higher prices for a prompt over `above` tokens, for models priced by prompt length."""

    above: int
    price: Price


@dataclass(frozen=True, slots=True)
class PriceTiers:
    """A model's prices, which may depend on how long the prompt is."""

    standard: Price
    long: LongPrompt | None = None

    def for_prompt(self, prompt_tokens: float) -> Price:
        if self.long is not None and prompt_tokens > self.long.above:
            return self.long.price
        return self.standard


PRICES: dict[str, PriceTiers] = {
    # Haiku 5.5 is priced by prompt length. The prompt counts every input token, cache reads and
    # writes included, and a request over the threshold pays the higher prices for all of it.
    "claude-haiku-5-5": PriceTiers(
        standard=Price(input=0.10, cache_write=0.125, cache_read=0.01, output=0.50),
        long=LongPrompt(
            above=100_000,
            price=Price(input=0.50, cache_write=0.625, cache_read=0.05, output=2.50),
        ),
    ),
    "claude-sonnet-5-5": PriceTiers(
        standard=Price(input=2.00, cache_write=2.50, cache_read=0.10, output=10.00),
    ),
    "claude-opus-5-5": PriceTiers(
        standard=Price(input=4.00, cache_write=5.00, cache_read=0.20, output=20.00),
    ),
}


@dataclass(frozen=True, slots=True)
class Tokens:
    """Token counts that may be fractional: averages and estimates, not one real request."""

    input: float = 0
    cache_write: float = 0
    cache_read: float = 0
    output: float = 0


type AnyUsage = Usage | Tokens
"""A real request's `Usage`, or `Tokens` for an estimate."""


def prices_for(model: str) -> PriceTiers:
    """The model's prices. A model with no prices can't be paid for, so it is refused."""
    try:
        return PRICES[model]
    except KeyError:
        raise UnpricedModelError(f"no prices for {model!r}; add them to PRICES first") from None


def prompt_tokens(usage: AnyUsage) -> float:
    """The request's prompt length as pricing counts it: every input token, cached or not."""
    return usage.input + usage.cache_write + usage.cache_read


def cost_usd(model: str, usage: AnyUsage) -> float:
    """What one request cost, in US dollars."""
    price = prices_for(model).for_prompt(prompt_tokens(usage))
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

    `prompt_tokens` should be an upper bound on the request's prompt; see
    `prompt_tokens_upper_bound` and `prompt_tokens_close_bound`.
    """
    price = prices_for(model).for_prompt(prompt_tokens)
    dearest_input = max(price.input, price.cache_write, price.cache_read)
    return (prompt_tokens * dearest_input + max_output_tokens * price.output) / 1_000_000


REQUEST_OVERHEAD_TOKENS = 1_000
"""Tokens a request may carry beyond its text: message framing and the API's tool-use prompt."""


def prompt_tokens_upper_bound(*parts: str) -> int:
    """An upper bound on the prompt tokens of a request made of `parts` that can't be exceeded.

    No token is shorter than one byte, so the UTF-8 length bounds the token count. It
    overestimates about three times over for English.
    """
    return sum(len(part.encode()) for part in parts) + REQUEST_OVERHEAD_TOKENS


TOKENS_PER_CL100K_BOUND = 2.0
"""Model tokens allowed per `cl100k_base` token in `prompt_tokens_close_bound`.

At least `Assumptions.tokenizer_ratio`, with room for text the model's tokenizer splits finer.
Checked after the pilot with the token-counting endpoint: every case's `ceiling` prompt at cycles 0
and 4 (96 prompts, the largest 104,144 tokens) came to 68% to 71% of its bound, and Sonnet 5.5
counts them the same as Haiku 5.5. Memories run 1.6 to 1.73 reader tokens per `cl100k_base` token.
"""


def prompt_tokens_close_bound(*parts: str) -> int:
    """A close bound on the prompt tokens of a request made of `parts`, for the run cap.

    Twice each part's `cl100k_base` count, or its UTF-8 length if that is smaller. Unlike
    `prompt_tokens_upper_bound` it rests on an assumption about the model's tokenizer, which a
    guard checks against every call's real usage.
    """
    text_tokens = sum(
        min(len(part.encode()), math.ceil(count_tokens(part) * TOKENS_PER_CL100K_BOUND))
        for part in parts
    )
    return text_tokens + REQUEST_OVERHEAD_TOKENS


IN_FLIGHT_POLL_SECONDS = 0.25
"""How often a guarded call waiting on calls in flight checks again."""


# The ledger.


@dataclass(frozen=True, slots=True)
class LedgerEntry:
    """One paid call. Holds no headers, request ids or account details: only what the call used
    and cost."""

    id: str
    """Random, so an entry found in both ledgers is counted once."""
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


COMMITTED_LEDGER = Path("results") / "ledger.jsonl.gz"
"""The ledger committed with the results, relative to the repository. Gzipped to keep the
repository small; each append adds one gzip member, which `gzip` reads as one stream."""


class Ledger:
    """An append-only file of paid calls, one JSON object per line, gzipped when the path ends
    in `.gz`."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @property
    def gzipped(self) -> bool:
        return self.path.suffix == ".gz"

    def _text(self) -> str:
        if not self.gzipped:
            return self.path.read_text()
        try:
            with gzip.open(self.path, "rt") as file:
                return file.read()
        except (OSError, EOFError, zlib.error, UnicodeDecodeError) as error:  # spend is unknown
            raise LedgerError(f"{self.path} can't be read: {error}") from None

    def entries(self) -> list[LedgerEntry]:
        """Every entry so far. A line that doesn't parse stops everything: spend can't be known."""
        if not self.path.exists():
            return []
        entries: list[LedgerEntry] = []
        for number, line in enumerate(self._text().splitlines(), start=1):
            try:
                entry = LedgerEntry(**json.loads(line))
                _aware(entry.time)
            except (ValueError, TypeError) as error:
                raise LedgerError(f"{self.path}:{number} is not a ledger entry: {error}") from None
            entries.append(entry)
        return entries

    def append(self, entry: LedgerEntry) -> None:
        """Add one entry as one whole line, flushed to disk before returning."""
        line = json.dumps(asdict(entry), separators=(",", ":")) + "\n"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("ab") as file:
            file.write(gzip.compress(line.encode(), mtime=0) if self.gzipped else line.encode())
            file.flush()
            os.fsync(file.fileno())


def spent(entries: Sequence[LedgerEntry], run_id: str | None = None) -> float:
    """Dollars in `entries`, or in those of one run."""
    return sum(e.usd for e in entries if run_id is None or e.run_id == run_id)


def union(*ledgers: Sequence[LedgerEntry]) -> list[LedgerEntry]:
    """Every entry in any of `ledgers`, each counted once."""
    return list({entry.id: entry for entries in ledgers for entry in entries}.values())


# The guard.


class SpendError(Exception):
    """A paid call was refused."""


class SpendCapError(SpendError):
    """The call's worst case would go past the run's cap or the project's."""


class CallsInFlightError(SpendCapError):
    """The call would fit under both caps once the calls in flight are recorded.

    `GuardedModel` and `GuardedProvider` wait and try again; a direct caller may do the same.
    """


class BoundExceededError(SpendError):
    """An earlier call used more than the bound it was allowed under, so the guard stopped."""


class RunStoppedError(SpendError):
    """The guard stopped, so no new call starts: the run called `SpendGuard.stop`, or a call
    failed after it may have been billed."""


class PlanNotFrozenError(SpendError):
    """The `plan-frozen` tag is missing or moved, so no paid call is allowed."""


class UnpricedModelError(SpendError):
    """The model has no entry in `PRICES`."""


class LedgerError(SpendError):
    """The ledger can't be read, so project spend is unknown."""


class PaidRunInProgressError(SpendError):
    """Another paid run on this machine holds the lock."""


def plan_is_frozen(repo: Path = REPO_ROOT) -> bool:
    """Whether the repository's `plan-frozen` tag points at `PLAN_FROZEN_AT`."""
    tag = f"refs/tags/{PLAN_FROZEN_TAG}^{{commit}}"
    result = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", tag],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode == 0 and result.stdout.strip() == PLAN_FROZEN_AT


def shared_spend_dir(repo: Path) -> Path:
    """`backread/` in the repository's shared git directory, common to all its worktrees."""
    result = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True,
        text=True,
        check=True,
    )
    return Path(result.stdout.strip()) / "backread"


def is_unbilled(error: BaseException) -> bool:
    """Whether the API rejected the request with a status, so nothing was billed.

    A 504 is left out: the request may have run before the gateway gave up.
    """
    return isinstance(error, anthropic.APIStatusError) and error.status_code != 504


class SpendGuard:
    """Prices, logs and caps every paid call of one run. Close it, or use it in a `with`."""

    def __init__(
        self,
        run_id: str,
        *,
        max_usd: float,
        ledger: Ledger | None = None,
        repo: Path = REPO_ROOT,
        since: str | None = None,
    ) -> None:
        """`since`, an ISO 8601 time with a zone, limits the run cap to entries made at or after
        it."""
        if not plan_is_frozen(repo):
            raise PlanNotFrozenError(
                f"{PLAN_FROZEN_TAG!r} in {repo} is missing or not at {PLAN_FROZEN_AT}: paid calls"
                " need the tag on the commit that froze PLAN.md"
            )
        _check_max_usd(max_usd)
        start = None if since is None else _aware(since)
        self.run_id = run_id
        self.max_usd = max_usd
        self.ledger = ledger or Ledger(repo / COMMITTED_LEDGER)
        shared_dir = shared_spend_dir(repo)
        self.shared_ledger = Ledger(shared_dir / "ledger.jsonl")
        self._lock_file = _lock(shared_dir / "paid-run.lock")
        try:
            committed, shared = self.ledger.entries(), self.shared_ledger.entries()
        except LedgerError:
            self.close()
            raise
        every_call = union(committed, shared)
        self._project_spent = spent(every_call)
        own: list[LedgerEntry] = []
        earlier: list[LedgerEntry] = []
        for e in every_call:
            if e.run_id == run_id:
                (earlier if start is not None and _aware(e.time) < start else own).append(e)
        self._run_spent = spent(own)
        self._earlier_spent = spent(earlier)
        self._in_flight: set[PaidCall] = set()
        self._stopped: SpendError | None = None
        self._lock = threading.Lock()

    def close(self) -> None:
        """Release the machine-wide paid-run lock."""
        if not self._lock_file.closed:
            self._lock_file.close()  # closing the file releases the lock

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def stop(self, reason: str) -> None:
        """Refuse every call from now on, with `RunStoppedError`. Calls in flight still land.

        A run calls this on its first error, so calls waiting for room don't start after it.
        """
        with self._lock:
            if self._stopped is None:
                self._stopped = RunStoppedError(reason)

    @property
    def project_spent(self) -> float:
        """Recorded spend over the whole project, this run included."""
        return self._project_spent

    @property
    def run_spent(self) -> float:
        """Recorded spend under this run id since `since`, earlier attempts at the run included.
        The run cap counts this."""
        return self._run_spent

    @property
    def earlier_spent(self) -> float:
        """Spend under this run id from before `since`, by an earlier run the cap leaves out."""
        return self._earlier_spent

    @contextmanager
    def paid_call(
        self,
        model: str,
        *,
        prompt_tokens: int,
        max_output_tokens: int,
        certain_prompt_tokens: int | None = None,
    ) -> Generator["PaidCall"]:
        """Allow one API request, or raise `SpendCapError` before it is made.

        `prompt_tokens` bounds the request's prompt for the run cap. `certain_prompt_tokens`, a
        bound that can't be exceeded, is used for the project cap; leave it out when
        `prompt_tokens` already is one. A request whose real prompt or cost comes in over
        `prompt_tokens` stops the guard with `BoundExceededError`.

        The request's worst case is held against both caps until it is recorded, so requests in
        flight at the same time can't overshoot together. A request that fits under both caps on
        its own but not beside the requests in flight raises `CallsInFlightError`, a
        `SpendCapError`, so the caller may wait and try again. A request that returns must be
        recorded with its usage. One the API rejected with a status (a 429, a 5xx other than a
        504, a 400) wasn't billed and is released. Any other error may come after billing (a
        timeout, or a refusal a wrapper turned into an error), so the certain worst case is
        recorded as an upper bound and the guard stops, so no call starts after it. Keep the
        block to one request: retries of anything but unbilled errors each need their own
        `paid_call`.
        """
        if self._lock_file.closed:
            raise SpendError("this guard is closed")
        certain = max(prompt_tokens, certain_prompt_tokens or 0)
        worst = worst_case_usd(
            model, prompt_tokens=prompt_tokens, max_output_tokens=max_output_tokens
        )
        certain_worst = worst_case_usd(
            model, prompt_tokens=certain, max_output_tokens=max_output_tokens
        )
        with self._lock:
            if self._stopped is not None:
                raise type(self._stopped)(*self._stopped.args)
            if self._project_spent + certain_worst > PROJECT_CAP_USD:
                raise SpendCapError(
                    f"project cap: ${self._project_spent:.4f} spent, next call up to "
                    f"${certain_worst:.4f}, cap ${PROJECT_CAP_USD:.2f}"
                )
            if self._run_spent + worst > self.max_usd:
                raise SpendCapError(
                    f"run cap: ${self._run_spent:.4f} spent on {self.run_id!r}, next call up to "
                    f"${worst:.4f}, --max-usd {self.max_usd:.2f}"
                )
            held = sum(c.worst_usd for c in self._in_flight)
            held_certain = sum(c.certain_worst_usd for c in self._in_flight)
            if (
                self._project_spent + held_certain + certain_worst > PROJECT_CAP_USD
                or self._run_spent + held + worst > self.max_usd
            ):
                raise CallsInFlightError(
                    f"${held:.4f} held by {len(self._in_flight)} calls in flight: the next call, "
                    f"up to ${worst:.4f}, fits once they are recorded"
                )
            call = PaidCall(self, model, prompt_tokens, worst, certain_worst)
            self._in_flight.add(call)
        try:
            yield call
        except BaseException as error:
            if not call.recorded:
                if is_unbilled(error):
                    self._release(call)
                else:
                    self._append(call, None)
            raise
        finally:
            call.closed = True
        if not call.recorded:
            self._append(call, None)
            raise RuntimeError(f"a paid call to {model} returned without being recorded")

    def _release(self, call: "PaidCall") -> None:
        with self._lock:
            self._in_flight.discard(call)
        call.recorded = True

    def _append(self, call: "PaidCall", usage: AnyUsage | None) -> LedgerEntry:
        """Record `usage`, or the call's certain worst case when its usage is unknown."""
        if usage is None:
            usd, tokens, upper_bound = call.certain_worst_usd, (0, 0, 0, 0), True
        else:
            usd = cost_usd(call.model, usage)
            tokens = (usage.input, usage.cache_write, usage.cache_read, usage.output)
            upper_bound = False
        entry = LedgerEntry(
            uuid.uuid4().hex,
            datetime.now(UTC).isoformat(timespec="seconds"),
            self.run_id,
            call.model,
            *(round(count) for count in tokens),
            usd=usd,
            upper_bound=upper_bound,
        )
        # Settled before writing: if a write fails, the call stays counted in memory and isn't
        # recorded a second time as a failed call.
        call.recorded = True
        with self._lock:
            self._in_flight.discard(call)
            self._project_spent += usd
            self._run_spent += usd
            # Stopped in the same step that records the call, so no call starts between the two.
            if self._stopped is None:
                self._stopped = _stop_reason(call, usage, usd)
            # The shared copy first: if writing the second fails, the cap still counts the call.
            self.shared_ledger.append(entry)
            self.ledger.append(entry)
        return entry


def _stop_reason(call: "PaidCall", usage: AnyUsage | None, usd: float) -> SpendError | None:
    """Why the guard stops once `call` lands with `usage` (`None` when it failed), if it does."""
    if usage is None:
        return RunStoppedError(
            f"a call to {call.model} failed and may have been billed, so the guard has stopped"
        )
    prompt = prompt_tokens(usage)
    if prompt > call.prompt_tokens or usd > call.worst_usd * (1 + 1e-9):
        return BoundExceededError(
            f"a call to {call.model} used {prompt:,.0f} prompt tokens and ${usd:.4f}, over the "
            f"{call.prompt_tokens:,} and ${call.worst_usd:.4f} it was allowed: the prompt bound "
            "was too low, so the guard has stopped"
        )
    return None


def _aware(text: str) -> datetime:
    """An ISO 8601 time, which must name its zone so times compare across machines."""
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        raise ValueError(f"{text!r} has no time zone")
    return moment


def _lock(path: Path) -> IO[str]:
    path.parent.mkdir(parents=True, exist_ok=True)
    file = path.open("a")
    try:
        fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        file.close()
        raise PaidRunInProgressError(
            f"another paid run holds {path}; paid runs go one at a time"
        ) from None
    return file


class PaidCall:
    """One allowed request, waiting for its usage."""

    def __init__(
        self,
        guard: SpendGuard,
        model: str,
        prompt_tokens: int,
        worst_usd: float,
        certain_worst_usd: float,
    ) -> None:
        self._guard = guard
        self.model = model
        self.prompt_tokens = prompt_tokens
        """The prompt bound the call was allowed under."""
        self.worst_usd = worst_usd
        """Its worst case at that bound, held against the run cap."""
        self.certain_worst_usd = certain_worst_usd
        """Its worst case at a bound that can't be exceeded, held against the project cap."""
        self.recorded = False
        self.closed = False

    def record(self, usage: AnyUsage) -> LedgerEntry:
        """Price the request's real usage and append it to the ledger."""
        if self.recorded or self.closed:
            raise RuntimeError("record a call once, inside its `paid_call` block")
        return self._guard._append(self, usage)  # pyright: ignore[reportPrivateUsage]


class GuardedModel:
    """A `Model` whose every call goes through a `SpendGuard`. The reader's paid calls use it.

    The worst case uses the inner model's `max_tokens` when it has one (`AnthropicModel` does);
    otherwise pass `max_output_tokens`.
    """

    def __init__(
        self,
        inner: Model,
        guard: SpendGuard,
        *,
        max_output_tokens: int | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        inner_cap: object = getattr(inner, "max_tokens", None)
        if isinstance(inner_cap, int):
            if max_output_tokens is not None and max_output_tokens != inner_cap:
                raise ValueError(
                    f"max_output_tokens {max_output_tokens} differs from the model's {inner_cap}"
                )
            max_output_tokens = inner_cap
        if max_output_tokens is None:
            raise ValueError("pass max_output_tokens: the model has no max_tokens")
        self.inner = inner
        self.guard = guard
        self.max_output_tokens = max_output_tokens
        self._sleep = sleep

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
        *,
        tool_choice: ToolChoiceParam | None = None,
        output_schema: Mapping[str, Any] | None = None,
    ) -> Reply:
        request = json.dumps(
            [list(messages), list(tools), tool_choice, output_schema], default=_block_dict
        )
        with ExitStack() as stack:
            call = self._admit(stack, system, request)
            reply = self.inner.complete(
                system,
                messages,
                tools,
                effort,
                cache_breakpoints,
                tool_choice=tool_choice,
                output_schema=output_schema,
            )
            call.record(reply.usage)
        return reply

    def _admit(self, stack: ExitStack, *parts: str) -> PaidCall:
        """Enter a `paid_call` for a request of `parts` on `stack`, waiting while calls in flight
        leave no room. The wait ends when they land or the guard stops."""
        close, certain = prompt_tokens_close_bound(*parts), prompt_tokens_upper_bound(*parts)
        while True:
            try:
                return stack.enter_context(
                    self.guard.paid_call(
                        self.name,
                        prompt_tokens=close,
                        max_output_tokens=self.max_output_tokens,
                        certain_prompt_tokens=certain,
                    )
                )
            except CallsInFlightError:
                self._sleep(IN_FLIGHT_POLL_SECONDS)


def _block_dict(block: object) -> object:
    """SDK blocks taken from a `Reply` serialise as the dicts the API is sent."""
    if isinstance(block, BaseModel):
        return block.to_dict()
    raise TypeError(f"can't size a {type(block).__name__} in a request")


class GuardedProvider(Provider):
    """A CompactBench `Provider` whose every request goes through a `SpendGuard`.

    Memory production calls the model through CompactBench's providers, not `Model`, so its
    paid calls use this. Each request gets its own `paid_call`, so an inner provider must not
    retry anything that may have been billed. A CompactBench `AnthropicProvider` therefore needs
    `max_retries=1` (it then retries only 429s, which aren't billed) and an SDK client with
    `max_retries=0`. Server errors other than 504 are retried here, one `paid_call` per attempt.
    `sleep` paces those retries and the wait for calls in flight.
    """

    key: ClassVar[str] = "guarded"

    def __init__(
        self,
        inner: Provider,
        guard: SpendGuard,
        *,
        max_attempts: int = 6,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if isinstance(inner, AnthropicProvider):
            provider_retries: object = inner._max_retries  # pyright: ignore[reportPrivateUsage]
            client_retries: object = getattr(inner._client, "max_retries", None)  # pyright: ignore[reportPrivateUsage]
            if provider_retries != 1 or client_retries != 0:
                raise ValueError(
                    "the inner AnthropicProvider would retry requests that may have been billed: "
                    f"it needs max_retries=1 (has {provider_retries}) and an SDK client with "
                    f"max_retries=0 (has {client_retries})"
                )
        self.inner = inner
        self.guard = guard
        self.max_attempts = max_attempts
        self._sleep = sleep

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        schema = json.dumps(request.json_schema) if request.json_schema is not None else ""
        parts = (request.system or "", request.cached_prefix or "", request.prompt, schema)
        close, certain = prompt_tokens_close_bound(*parts), prompt_tokens_upper_bound(*parts)
        # CompactBench's Anthropic provider raises a smaller cap to this.
        max_output = max(request.max_tokens, ANTHROPIC_MIN_MAX_TOKENS)
        attempt = 1
        while True:
            try:
                with ExitStack() as stack:
                    call = await self._admit(stack, request.model, close, certain, max_output)
                    response = await self.inner.complete(request)
                    # CompactBench's Anthropic provider reports the uncached input as
                    # `prompt_tokens` and the cache counts in `raw`.
                    call.record(
                        Usage(
                            input=response.prompt_tokens,
                            cache_write=int(response.raw.get("cache_creation_input_tokens") or 0),
                            cache_read=int(response.raw.get("cache_read_input_tokens") or 0),
                            output=response.completion_tokens,
                        )
                    )
                return response
            except anthropic.InternalServerError as error:
                # 429s are already retried inside CompactBench's provider.
                if not is_unbilled(error) or attempt >= self.max_attempts:
                    raise
                await self._sleep(retry_delay(error, attempt))
                attempt += 1

    async def _admit(
        self, stack: ExitStack, model: str, close: int, certain: int, max_output_tokens: int
    ) -> PaidCall:
        """Enter a `paid_call` on `stack`, waiting while calls in flight leave no room. The wait
        ends when they land or the guard stops."""
        while True:
            try:
                return stack.enter_context(
                    self.guard.paid_call(
                        model,
                        prompt_tokens=close,
                        max_output_tokens=max_output_tokens,
                        certain_prompt_tokens=certain,
                    )
                )
            except CallsInFlightError:
                await self._sleep(IN_FLIGHT_POLL_SECONDS)


# The run cap on the command line.


def add_max_usd_argument(parser: argparse.ArgumentParser, *, required: bool = True) -> None:
    """Add the `--max-usd` every paid command takes. It caps the run, never the project.

    A command that can also run without paying (such as an estimate) passes `required=False` and
    must refuse to pay when it is missing.
    """
    parser.add_argument(
        "--max-usd",
        type=_max_usd,
        required=required,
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

_SMALL_MEMORY, _BIG_MEMORY = BUDGETS
MEMORY_TOKENS = {
    "summary": _SMALL_MEMORY,
    "summary-big": _BIG_MEMORY,
    "search": _SMALL_MEMORY,
    "search-nudged": _SMALL_MEMORY,
}
"""The memory each arm shows, at its full budget."""


@dataclass(frozen=True, slots=True)
class Assumptions:
    """What the estimator can't count before a run: how much the reader writes and how often it
    searches. Each set is measured from saved traces of one model at one effort (`ASSUMPTIONS`).

    Prompts are counted, not assumed (`backread_exp.estimate`), except for a memory not produced
    yet, which `tokenizer_ratio` converts from its budget.
    """

    source: str
    """Where the numbers were measured, for the estimate's printout."""
    output_per_request: Mapping[str, int]
    """Mean output tokens per request in each arm, thinking included, over every request."""
    tool_rounds: Mapping[str, Mapping[int, int]]
    """For each search arm, how many questions took each number of tool rounds (the requests
    after the first). A round may hold several calls, and the call refused at the 3-search limit
    still takes a round. An arm without an entry never searches."""
    search_result: int
    """Tokens each tool round adds to the next request beyond the reply before it: the tool calls'
    results and their framing."""
    tokenizer_ratio: float = 1.65
    """Reader tokens per `cl100k_base` token of a memory. Measured on the pilot's memories:
    1.65 at the 1,024-token budget and 1.63 at 4,096, which run within 3% of their budget."""

    def round_shares(self, arm: str) -> list[tuple[int, float]]:
        """Each number of tool rounds a question in `arm` may take, with its share of questions."""
        counts = self.tool_rounds.get(arm)
        if not counts:
            return [(0, 1.0)]
        total = sum(counts.values())
        return [(rounds, n / total) for rounds, n in sorted(counts.items())]


PILOT = Assumptions(
    source="the pilot (claude-haiku-5-5, high, 111 questions per arm)",
    output_per_request={
        "floor": 70,
        "summary": 174,
        "summary-big": 215,
        "search": 241,
        "search-nudged": 202,
        "ceiling": 407,
    },
    tool_rounds={
        "search": {0: 55, 1: 45, 2: 10, 3: 1},
        "search-nudged": {1: 46, 2: 62, 3: 2, 4: 1},
    },
    search_result=507,
)
"""`claude-haiku-5-5` at `high`, from the pilot's traces: the first 3 cases' in
`results/runs/main-claude-haiku-5-5`, which the main run resumed."""

SONNET_HIGH = replace(
    PILOT,
    source="a sample (claude-sonnet-5-5, high, 24 questions per arm)",
    output_per_request={
        **PILOT.output_per_request,
        "summary": 37,
        "summary-big": 140,
        "search": 120,
        "search-nudged": 114,
    },
    tool_rounds={"search": {0: 6, 1: 10, 2: 8}, "search-nudged": {1: 12, 2: 11, 3: 1}},
    search_result=435,
)
"""`claude-sonnet-5-5` at `high` on its four arms, from a paid sample: the second-model question
set on the pilot's 3 cases (`results/calibration/reader-sonnet-high`). `floor` and `ceiling`, which
it never runs, keep the pilot's numbers."""

SONNET_MEDIUM = replace(
    SONNET_HIGH,
    source="a sample (claude-sonnet-5-5, medium, 24 questions per arm)",
    output_per_request={
        **PILOT.output_per_request,
        "summary": 14,
        "summary-big": 41,
        "search": 75,
        "search-nudged": 74,
    },
    tool_rounds={"search": {0: 7, 1: 13, 2: 3, 3: 1}, "search-nudged": {0: 5, 1: 13, 2: 4, 3: 2}},
    search_result=324,
)
"""As `SONNET_HIGH`, at `medium` (`results/calibration/reader-sonnet-medium`)."""

OPUS_HIGH = replace(
    PILOT,
    source="a sample (claude-opus-5-5, high, 24 questions per arm)",
    output_per_request={
        **PILOT.output_per_request,
        "summary": 71,
        "summary-big": 104,
        "search": 94,
        "search-nudged": 92,
    },
    tool_rounds={"search": {0: 3, 1: 5, 2: 12, 3: 4}, "search-nudged": {1: 2, 2: 16, 3: 6}},
    search_result=304,
)
"""`claude-opus-5-5` at `high` on its four arms, from a paid sample: the second-model question set
on the pilot's 3 cases (`results/calibration/reader-opus-high`). `floor` and `ceiling`, which it
never runs, keep the pilot's numbers."""

ASSUMPTIONS: dict[tuple[str, Effort], Assumptions] = {
    ("claude-haiku-5-5", "high"): PILOT,
    ("claude-sonnet-5-5", "high"): SONNET_HIGH,
    ("claude-sonnet-5-5", "medium"): SONNET_MEDIUM,
    ("claude-opus-5-5", "high"): OPUS_HIGH,
}


def assumptions_for(model: str, effort: Effort) -> Assumptions:
    """The measured assumptions for `model` at `effort`, or the pilot's, marked as borrowed in
    their `source`, if none were measured."""
    measured = ASSUMPTIONS.get((model, effort))
    if measured is not None:
        return measured
    return replace(PILOT, source=f"{PILOT.source}, borrowed: none measured for {model} at {effort}")


@dataclass(frozen=True, slots=True)
class Estimate:
    """Expected tokens and dollars."""

    requests: float
    input: float
    cache_write: float
    cache_read: float
    output: float
    usd: float


def estimate(model: str, requests: Sequence[AnyUsage], *, times: float = 1) -> Estimate:
    """Price `requests`, repeated `times` over. Each request is priced on its own, so a long
    prompt pays its higher tier."""
    return Estimate(
        requests=len(requests) * times,
        input=sum(r.input for r in requests) * times,
        cache_write=sum(r.cache_write for r in requests) * times,
        cache_read=sum(r.cache_read for r in requests) * times,
        output=sum(r.output for r in requests) * times,
        usd=sum(cost_usd(model, r) for r in requests) * times,
    )
