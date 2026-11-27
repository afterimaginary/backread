# Architecture

The planned components, from [the brief](brief.md). What exists so far is under [Built so far](#built-so-far).

- **Search module:** BM25 keyword search over a list of records, with capped snippets. Knows nothing about the benchmark or Claude Code.
- **Experiment harness:** loads CompactBench cases, produces one fixed compacted memory per case and cycle, runs each arm's reader loop against a model (real or fake), scores answers mechanically and writes one trace line per question.
- **Report:** regenerates every table and chart from saved traces.
- **`backread` command and plugin:** reads Claude Code transcript files, indexes them with the search module, and exposes `search` and `get`.

## Built so far

- **Model interface** (`backread_exp.model`): every model call goes through `Model.complete(system, messages, tools, effort, cache_breakpoints) -> Reply`. A `Reply` holds the content blocks (sent back unchanged as the next assistant turn), the stop reason (a refusal is a stop reason, not an exception), usage split into input, cache write, cache read and output, and the raw reply for the trace. `FakeModel` replays scripted replies and records each request, so the harness runs offline. `AnthropicModel` is the only code that calls the API: adaptive thinking at the given effort, `tool_choice` auto, no sampling parameters, credentials resolved by the SDK, and its own retries on 429 and 5xx (not on timeouts, which may already be billed).
- **Scoring** (`backread_exp.scoring`): CompactBench's scorer, pinned exactly. See [scoring notes](scoring-notes.md).

## Layout

```
src/backread/            the tool: search.py, transcript.py, cli.py. Standard library only.
src/backread_exp/        the experiment harness, one module per stage (dataset, sample, compact,
                         model, reader, arms, scoring, cost, trace, run, analyze, charts)
plugin/                  the Claude Code plugin (manifest, skill, hook)
data/memories/           saved compacted memories, committed
results/                 traces (.jsonl.gz), ledger.jsonl, summary.json and charts, committed
tests/fixtures/claude-code/<version>/   captured Claude Code transcripts
```

## Dependency boundary

- `backread` has no third-party dependencies, and a test checks that importing it loads none. The published wheel contains only this package.
- `backread_exp` runs from a source checkout. Its packages (`compactbench`, `anthropic`, `matplotlib`) live in the `experiment` dependency group, which `uv sync` installs by default alongside `dev`. It may import `backread`; `backread` never imports it.

The modules are placeholders for now; this file will describe each component as it lands.
