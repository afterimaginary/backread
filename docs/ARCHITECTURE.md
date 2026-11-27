# Architecture

Nothing is built yet. The planned components, from [the brief](brief.md):

- **Search module** (`backread/search.py`, built): BM25 keyword search over a list of `(id, text)` records, standard library only, with no knowledge of the benchmark or Claude Code. Records are split into chunks of about 800 characters at paragraph, line, sentence or word breaks, and each chunk is scored on its own. The tokeniser keeps identifiers, versions, money and dates whole (`INC-4412`, `v2.4.0`, `$12,500`, `2026-03-01`) and also indexes their parts, so an exact match outranks a near miss while `4412` still finds `INC-4412`. `Index.search(query, k=3, snippet_chars=500, total_chars=1600)` returns snippets cut from the best chunks around their matching terms, each with its record id and a chunk handle (`<record id>#<n>`) that `Index.chunk` resolves.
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
results/                 traces (.jsonl.gz), ledger.jsonl, summary.json and charts, committed
tests/fixtures/claude-code/<version>/   captured Claude Code transcripts
```

## Dependency boundary

- `backread` has no third-party dependencies, and a test checks that importing it loads none. The published wheel contains only this package.
- `backread_exp` runs from a source checkout. Its packages (`compactbench`, `anthropic`, `matplotlib`) live in the `experiment` dependency group, which `uv sync` installs by default alongside `dev`. It may import `backread`; `backread` never imports it.

## Components

- **Dataset** (`backread_exp.dataset`): `load_practice()` returns the 48 cases of CompactBench's `practice@2.0.1` as frozen `Case` → `Cycle` → `Turn` / `Question` objects. It uses CompactBench's own `expand_suite`, which generates the cases locally from seeds; the only download is tiktoken's `cl100k_base` file on first use, which the generator needs to size conversations, so every later load is offline; it refuses to load if the installed CompactBench has a different suite version, and a test pins a digest of the suite's content. `Turn` has no `tags` field, so generation metadata never reaches the index or a model. `Question` is CompactBench's `Probe`, unchanged, so its scoring and question rendering apply directly. The suite's shape is in [dataset-notes.md](dataset-notes.md).

The other modules are placeholders for now; this file will describe each component as it lands.
