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

## The `memories` command

```
uv run python -m backread_exp memories --cases 3 --budget 1024 --estimate
uv run python -m backread_exp memories --cases 3 --budget 1024 --max-usd 0.10
```

It takes the first `--cases` cases in case order (PLAN.md, `backread_exp.sample`) and produces every memory at one budget (`backread_exp.memories`).

- **Files.** Each memory is written as soon as it is made, to `data/memories/<budget>/<case id>/<cycle>.json`: the rendered `text` the arms read, its `cl100k_base` `tokens`, the compactor's `usage` (input, cache write, cache read and output tokens, as `sectioned-summary` records them in its artifact), and the compactor's `artifact`, which the next cycle's request carries.
- **Reruns.** Memories already saved are skipped, so a rerun calls nothing. A case cut off part way resumes at its first missing cycle, from the saved artifact of the cycle before, so the chain is the same as an uninterrupted run's. Any later cycle already saved was compacted from the missing one, so it is made again; the estimate lists those. `--max-usd` caps everything spent under the run's name, `memories-<budget>-<cases>-cases`, so a resumed run's cap covers its earlier attempts too.
- **Estimate.** `--estimate` prints the projected tokens and dollars for the memories still to make and calls nothing; a paid run prints the same estimate first. Input follows CompactBench's projection (below): each call reads the cycle's new turns, the previous summary at its full budget, and 200 tokens of prompt, all in `cl100k_base` tokens, converted to Haiku's at 1.53, the ratio the first paid run billed. Output is that run's mean per call, thinking included: 4,159 tokens at 1,024 and 10,356 at 4,096 (`memories.MEASURED_OUTPUT_TOKENS`), instead of CompactBench's assumption that a call writes its budget. Estimated from scratch, the 3 pilot cases come to $0.0637 at 1,024 and $0.1158 at 4,096, against $0.0635 and $0.1157 spent; a test keeps the estimate within 10% of the ledger. All 48 cases come to about $1.02 at 1,024 and $1.85 at 4,096, or $0.95 and $1.73 for the 45 still to make.
- **Credentials, CompactBench's request handling.** CompactBench's `AnthropicProvider` reads its key only from its own variable, so `compact.CompactorAnthropicProvider` overrides only `__init__`: a bare `anthropic.AsyncAnthropic(max_retries=0)`, which resolves credentials itself (an API key or an `ant auth login` profile), and `max_retries=1`. Its `complete` is kept: it raises `max_tokens` to at least 1,024, and raises when thinking uses up `max_tokens` before any text. That relies on private attributes, which the exact CompactBench pin makes safe.
- **Spend guard.** Every paid call goes through `cost.GuardedProvider` under a `SpendGuard` for the run `memories-<budget>-<cases>-cases`, so `--max-usd` (required for a paid run) and the project cap both apply and each call lands in the ledger. `GuardedProvider` refuses an `AnthropicProvider` that would retry a request that may have been billed: with `max_retries=1` CompactBench retries only 429s, and the SDK client's own retries (which include timeouts) are off. `GuardedProvider` retries server errors other than 504 itself, with one guarded call per attempt. Against the run cap each call holds its close worst case (twice the prompt's `cl100k_base` count plus the 16,000-token output cap, about $0.016 for a pilot case's first cycle) until it lands; a call with no room beside those in flight waits for them. A call that fails after it may have been billed is logged at its certain worst case (the prompt's byte length, about $0.11 for a first cycle). A refused or failed call stops the run and its guard: no new call starts, calls waiting for room included, calls already in flight finish and are saved, and every memory saved before stays.
- **First paid run (3 cases, #19).** Haiku wrote more than either budget allows, so most memories were trimmed to fit: all 15 at 1,024 and 12 of 15 at 4,096 carry the compactor's "trimmed to fit" warning and end mid-sentence, at the budget minus the 8-token margin (1,016 and 4,088 tokens; the 4,096 memories average 3,983). Trimming cuts the summary's tail, so it can drop facts the questions ask about, which the report should list among its limitations. Each compactor call wrote far more than the memory, thinking included: on average 4,159 output tokens at 1,024 and 10,356 at 4,096, compared with the 1,331 and 5,325 the estimate then assumed. So that estimate was low: $0.0635 was spent against $0.0376 at 1,024 (1.69x), and $0.1157 against $0.0723 at 4,096 (1.60x). The estimate now uses these measured tokens (above, #65).
- **The other 45 cases (#22).** Both budgets for every case after the pilot's 3, 225 memories each, so all 48 cases now have memories. The estimate held: $0.9695 was spent against $0.9522 at 1,024 (1.02x), and $1.7903 against $1.7340 at 4,096 (1.03x), $2.7598 against $2.6862 in all. Each call wrote a little more than the pilot's mean, 4,321 output tokens at 1,024 and 10,863 at 4,096, and read 21,482 and 25,256 tokens of input. Trimming looks the same as in the pilot: all 225 memories at 1,024 are cut at the budget minus the 8-token margin (1,016 tokens, or 1,015 for 16 of them), and 177 of 225 at 4,096 carry the warning. Over all 48 cases the 1,024 memories average 1,016 tokens and the 4,096 memories 3,984 (2,582 to 4,088).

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

The output projection assumes each call writes exactly the budget in tokens. Haiku also thinks at effort `low`, and thinking is billed as output, so the real output runs higher; `memories` estimates with the first paid run's measured tokens instead (above).
