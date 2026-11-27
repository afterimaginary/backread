# Architecture

Nothing is built yet. The planned components, from [the brief](brief.md):

- **Search module:** BM25 keyword search over a list of records, with capped snippets. Knows nothing about the benchmark or Claude Code.
- **Experiment harness:** loads CompactBench cases, produces one fixed compacted memory per case and cycle, runs each arm's reader loop against a model (real or fake), scores answers mechanically and writes one trace line per question.
- **Report:** regenerates every table and chart from saved traces.
- **`lookback` command and plugin:** reads Claude Code transcript files, indexes them with the search module, and exposes `search` and `get`.

This file will describe the real structure as it lands.
