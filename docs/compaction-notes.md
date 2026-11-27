# Compaction notes

How the experiment gets its memories: CompactBench's `sectioned-summary` compactor at its default settings, run once per case, cycle and budget (1,024 and 4,096 tokens), without paying for CompactBench's own reader.

## Which path

**Call the compactor class directly.** `backread_exp.compact.produce_memories` builds `SectionedSummaryCompactor(provider, "claude-haiku-5-5")` and calls `compact` once per cycle, the way CompactBench's runner does: cycle 0 gets the whole opening conversation, each later cycle gets the previous artifact plus only the turns since. The memory is the rendered artifact (`render_artifact`), cut to the budget if it overran, which is exactly what the runner shows its reader.

A test runs CompactBench's own cycle runner (`execute_cycle`) beside it on the first case with the same stub provider, and checks that both send the same five compactor prompts and produce the same five memories (`tests/test_compact.py`).

`scripts/compaction_spike.py` shows it end to end with a stub provider and no model calls:

```
$ uv run python scripts/compaction_spike.py
case mixed-elite-c4-27718baeca50600b, 5 cycles

budget 1,024: 5 compactor calls
  cycle 0: 1,016 tokens, starts '- Stub fact 0 from cycle 0.'
  ...
  cycle 4: 1,016 tokens, starts '- Stub fact 0 from cycle 4.'

budget 4,096: 5 compactor calls
  cycle 0: 4,088 tokens, starts '- Stub fact 0 from cycle 0.'
  ...
  cycle 4: 4,088 tokens, starts '- Stub fact 0 from cycle 4.'
```

The stub returns summaries longer than either budget, so these memories show the trimming: the compactor cuts the summary's tail to fit, with an 8-token margin.

### Why not `compactbench run --traces`

- The runner always runs its reader on every question after every cycle: 714 extra calls over the suite, which this experiment would throw away because it has its own reader.
- CompactBench's Anthropic provider reads its key only from `COMPACTBENCH_ANTHROPIC_API_KEY`. This project builds its client with a bare `anthropic.Anthropic()` so it resolves credentials itself (an API key or an `ant auth login` profile), and the CLI can't do that.

## What the memory producer needs (Milestone 1)

- **Its own credentials, CompactBench's request handling.** CompactBench's `AnthropicProvider` can't be used as is, for the credentials reason above, but its `complete` should be kept: it raises `max_tokens` to at least 1,024, retries transient and overload errors with backoff, and raises when thinking uses up `max_tokens` before any text. The simplest way is a subclass that overrides only `__init__` to set `self._client = anthropic.AsyncAnthropic().with_options(max_retries=0)` and `self._max_retries = 1`. That relies on private attributes, which the exact CompactBench pin makes safe. `produce_memories` takes any provider, so nothing else changes.
- **Spend guard.** Paid compactor calls go through `backread_exp.cost.GuardedProvider`, which caps and logs each request. It refuses an `AnthropicProvider` that would retry a request that may have been billed: with `max_retries=1` CompactBench retries only 429s, and the SDK client's own retries (which include timeouts) must be off. `GuardedProvider` retries server errors other than 504 itself, with one guarded call per attempt.
- **Not checked yet: a real call.** Whether that client picks up the `ant auth login` profile, and what Haiku's summaries actually look like at each budget, need a paid call. This spike made none; the first real memories come from the pilot.

## Defaults the compactor runs at

Nothing is tuned. These are CompactBench 0.3.0's defaults for `sectioned-summary` 1.0.0:

| Setting | Value |
| --- | --- |
| Model calls per cycle | 1 |
| Reasoning effort | `low` (the default for every built-in compactor) |
| `max_tokens` | 16,000 at both budgets: a cap with room for thinking, billed only as used |
| Length instruction in the prompt | "Stay under 716 words" at 1,024 tokens, "Stay under 2867 words" at 4,096 (0.7 words per token) |
| Budget enforcement | The compactor trims the summary's tail to fit; the runner (and `produce_memories`) also cuts the rendered text at the budget as a fallback |

The two budgets are separate chains: cycle 3's 4,096-token memory is compacted from cycle 2's 4,096-token memory, never from the 1,024-token one.

## Model calls per case

One call per cycle, so **5 calls per case per budget, 10 per case for both budgets**. All 48 cases at both budgets is 480 calls; the 3-case pilot is 30.

## `compactbench run --estimate`

Printed with no API calls (`--estimate` makes none). The reader model and effort match the main run so the reader line is comparable, but the experiment only pays for the compaction method line: about **$0.46 at 1,024 tokens and $0.89 at 4,096, $1.35 for both** over all 48 cases.

```
$ uv run compactbench run --estimate -m built-in:sectioned-summary -s practice \
    -p anthropic --model claude-haiku-5-5 --reader-effort high --budget 1024
Run plan
--------
  cases: 48   probes asked: 4,546

Compaction method (anthropic / claude-haiku-5-5)
  calls: 240   input: 3,377,575   output: 245,760   cost: ~$0.46
Reader (anthropic / claude-haiku-5-5)
  calls: 714   input: 1,259,965   output: 272,760   cost: ~$0.26

Estimated total: ~$0.72 USD (no prompt-caching discount)
Prices as of 2026-11-01 — verify against the provider before relying on them.
Methods that make several calls per cycle cost proportionally more.
```

```
$ uv run compactbench run --estimate -m built-in:sectioned-summary -s practice \
    -p anthropic --model claude-haiku-5-5 --reader-effort high --budget 4096
Run plan
--------
  cases: 48   probes asked: 4,546

Compaction method (anthropic / claude-haiku-5-5)
  calls: 240   input: 3,967,399   output: 983,040   cost: ~$0.89
Reader (anthropic / claude-haiku-5-5)
  calls: 714   input: 3,453,373   output: 272,760   cost: ~$0.48

Estimated total: ~$1.37 USD (no prompt-caching discount)
Prices as of 2026-11-01 — verify against the provider before relying on them.
Methods that make several calls per cycle cost proportionally more.
```

The output projection assumes each call writes exactly the budget in tokens. Haiku also thinks at effort `low`, and thinking is billed as output, so the real output may run higher; the pilot's measured tokens recalibrate it.
