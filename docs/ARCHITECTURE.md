# Architecture

Nothing is built yet. The planned components, from [the brief](brief.md):

- **Search module:** BM25 keyword search over a list of records, with capped snippets. Knows nothing about the benchmark or Claude Code.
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

The modules are placeholders for now; this file will describe each component as it lands.
