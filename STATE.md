# Project State

**Goal:** measure whether an agent can recover what its context summary dropped by searching the original conversation, and ship the winning setup as a small Claude Code tool.

## Where We Are

Repository set up, with `make ready` / `make verify` / `make test` and the `verify` check. The practice suite loads, answers score with CompactBench's scorer, and memories come from calling CompactBench's compactor directly (tested with a stub provider only). No reader or arms yet.

## Features

- [ ] Load a CompactBench case and score one question (Milestone 0)
- [ ] All six arms run end to end against a fake model (Milestone 1)
- [ ] Pilot run on 3 cases (Milestone 2)
- [ ] Full run and `REPORT.md` (Milestone 3)
- [ ] `backread` command and Claude Code plugin (Milestone 4)
- [ ] README with the finding and the chart (Milestone 5)

## Recently Done

- Trace schema, writer with resume, and reader, with the [trace format](docs/trace-format.md) (#11)
- Model interface, scripted fake model and Anthropic client (#8)
- BM25 search module with capped snippets (#7)
- How memories are produced: calling CompactBench's compactor directly, with [compaction notes](docs/compaction-notes.md) (#5)
- Practice suite loader and [dataset notes](docs/dataset-notes.md) (#3)
- Scoring wrapper over CompactBench 0.3.0's scorer, pinned exactly (#4)
- Package layout, dependency groups and Make targets (#2)
- Repository setup

## Up Next

1. Milestone 0 issues (filed from [docs/brief.md](docs/brief.md))

## Needs Your Decision

- None.

## Notes

- Every paid run prints its estimate first and stops at its hard cap; a project-wide ledger stops at 100 US dollars.
