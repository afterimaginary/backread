# Architecture

The components, from [the brief](brief.md). Each is planned unless marked built:

- **Search module** (`backread/search.py`, built): BM25 keyword search over `(id, text)` records, split into chunks of about 800 characters, returning capped snippets with a record id and chunk handle. Standard library only, with no knowledge of the benchmark or Claude Code. The module docstrings describe the tokeniser, chunking and snippet rules.
- **Experiment harness:** loads CompactBench cases, produces one fixed compacted memory per case and cycle, runs each arm's reader loop against a model (real or fake), scores answers mechanically and writes one trace line per question.
- **Report:** regenerates every table and chart from saved traces.
- **`backread` command and plugin:** reads Claude Code transcript files, indexes them with the search module, and exposes `search` and `get`.

## Layout

```
src/backread/            the tool: search.py, transcript.py, cli.py. Standard library only.
src/backread_exp/        the experiment harness, one module per stage (dataset, sample, compact,
                         model, reader, arms, scoring, cost, trace, run, analyze, charts)
plugin/                  the Claude Code plugin (manifest, skill, hook)
data/memories/           saved compacted memories, committed
data/question-sets.csv   the seeded case order and both question sets, committed
results/                 traces (.jsonl.gz), ledger.jsonl, summary.json and charts, committed
tests/fixtures/claude-code/<version>/   captured Claude Code transcripts
```

## Dependency boundary

- `backread` has no third-party dependencies, and a test checks that importing it loads none. The published wheel contains only this package.
- `backread_exp` runs from a source checkout. Its packages (`compactbench`, `anthropic`, `matplotlib`) live in the `experiment` dependency group, which `uv sync` installs by default alongside `dev`. It may import `backread`; `backread` never imports it.

## Components

- **Dataset** (`backread_exp.dataset`): `load_practice()` returns the 48 cases of CompactBench's `practice@2.0.1` as frozen `Case` → `Cycle` → `Turn` / `Question` objects. It uses CompactBench's own `expand_suite`, which generates the cases locally from seeds; the only download is tiktoken's `cl100k_base` file on first use, which the generator needs to size conversations, so every later load is offline; it refuses to load if the installed CompactBench has a different suite version, and a test pins a digest of the suite's content. `Turn` has no `tags` field, so generation metadata never reaches the index or a model. `Question` is CompactBench's `Probe`, unchanged, so its scoring and question rendering apply directly. The suite's shape is in [dataset-notes.md](dataset-notes.md).
- **Question sets** (`backread_exp.sample`, built): the seeded case order and the two question sets PLAN.md fixes, written once to `data/question-sets.csv` by `scripts/write_question_sets.py`. Each row is a set (`main` or `second-model`), the case's rank in case order, the case id, cycle, question key and family; the main set comes first, then the second-model set, both in case order. Runs read it with `read_manifest()` and take a run of *n* cases with `select(entries, set, n)`, so every run asks the same questions whatever its size. A test regenerates the file from the suite and requires it to be byte-identical.
- **Model interface** (`backread_exp.model`): every reader call goes through `Model.complete(system, messages, tools, effort, cache_breakpoints, *, tool_choice, output_schema) -> Reply`. A `Reply` holds the content blocks (sent back unchanged as the next assistant turn), the stop reason (a refusal is a stop reason, not an exception), usage split into input, cache write, cache read and output, and the raw reply for the trace. `FakeModel` replays scripted replies and records each request, so the harness runs offline. `AnthropicModel` is how the reader calls the API (memories are produced through CompactBench's own provider, above): adaptive thinking at the given effort, `tool_choice` auto unless the caller sets one, the answer schema in `output_config.format` when given, no sampling parameters, credentials resolved by the SDK, and its own retries on 429 and 5xx (not on timeouts or 504s, which may already be billed).
- **Scoring** (`backread_exp.scoring`): CompactBench's scorer, pinned exactly. See [scoring notes](scoring-notes.md).
- **Compaction** (`backread_exp.compact`): `produce_memories(case, budget=, provider=)` runs CompactBench's `sectioned-summary` compactor over a case's cycles in order and returns one `Memory` per cycle, the rendered text CompactBench's reader would see, at most `budget` tokens. It calls the compactor class directly with any CompactBench `Provider`, so CompactBench's own reader never runs; one model call per cycle. Why this path, and the defaults it runs at: [compaction-notes.md](compaction-notes.md).
- **Cost** (`backread_exp.cost`): every paid call goes through a `SpendGuard`. Before a request, the guard bounds the prompt by the request's UTF-8 length and adds the output cap. It prices that worst case from a dated price table (`PRICES`: Haiku 5.5's two prompt-length tiers either side of 100,000 tokens, Sonnet 5.5, cache writes and reads). It refuses the request if that could take the run past its required `--max-usd` or the project past `PROJECT_CAP_USD` ($100, a constant no flag can change). After the request it prices the real usage and appends one line (run id, model, tokens and dollars, nothing else) to two ledgers. `results/ledger.jsonl` is committed with the run's results. A copy in the shared git directory sees every worktree on the machine. Project spend counts every entry found in either ledger, once (entries carry a random id), and a lock in the shared directory allows one paid run at a time. Requests the API rejected with a status (other than 504) weren't billed and are released. Any other failure is logged at its worst case, marked `upper_bound`. No guard can be built without the `plan-frozen` tag. `GuardedModel` wraps a `Model` for the reader. `GuardedProvider` wraps a CompactBench `Provider` for memory production, so both kinds of call are capped. `estimate()` turns tokens × calls into dollars, from per-arm `assumed_question()` sizes before the pilot and from measured usages after it.
- **Reader loop** (`backread_exp.reader`, built): `answer_question(model, prompt, question, effort, slot, writer, price)` asks one question and writes its trace. The loop itself, `read`, sends the request PLAN.md freezes (system text, a context message and a question message, the answer schema, and the `search_conversation` tool when the arm's `Prompt` carries a search index), passes every reply back unchanged, and runs at most 3 searches: a later call gets the limit message and the next request allows no tool calls. A reply that ends its turn without a `Q1` object is retried once as the same request with no tool calls allowed; a refusal or `max_tokens` stop is not retried and has no answer. The answer is scored with CompactBench's scorer and priced per request through the `price` function it is given. Plain code over `Model.complete`, no agent framework.
- **Traces** (`backread_exp.trace`): `TraceWriter(run_dir)` appends one `Trace` line per question to a run directory and stores each context the reader saw once per run, under its SHA-256. Files are gzipped on close; opening a writer on an existing run resumes it and reports which questions are done. `read_traces` and `read_contexts` read a run back, open or closed. The format: [trace-format.md](trace-format.md).

The other modules are placeholders for now; this file will describe each component as it lands.
