# Project State

**Goal:** measure whether an agent can recover what its context summary dropped by searching the original conversation, and ship the winning setup as a small Claude Code tool.

## Where We Are

The harness is built and runs end to end offline (`make offline`) against fake models. [PLAN.md](../../PLAN.md) fixes the hypotheses, prompts, seeds and gates; CI fails if anything above its Deviations section changes after the `plan-frozen` tag. The pilot passed all five gates, the memories exist for all 48 cases at both budgets, and the main run on `claude-haiku-5-5` has all six arms on all 48 cases, with a second `summary` run for the flip rate, and the second-model run on `claude-sonnet-5-5` has four arms on all 48 cases. The `backread` command and the Claude Code plugin are built and were tried in a real compacted session. `make report` regenerates every number, table and chart from the saved runs into `REPORT.md`'s generated blocks, and `verify` fails if they're stale. [REPORT.md](../../REPORT.md) is written: three of four hypotheses pass (the nudge one fails), and it names `search` as the arm to ship. The README leads with the plugin, with the finding and the main chart as the test behind it. The repository is public, and a tag ruleset stops `plan-frozen` from being deleted or moved.

## Features

- [x] Load a CompactBench case and score one question (Milestone 0)
- [x] All six arms run end to end against a fake model (Milestone 1)
- [x] Pilot run on 3 cases (Milestone 2)
- [x] Full run and `REPORT.md` (Milestone 3)
- [x] `backread` command and Claude Code plugin (Milestone 4)
- [x] README with the finding and the chart (Milestone 5)

## Recently Done

- The README headline matches the evidence: search ties the bigger summary after one compaction and leads after five on all three models, the bigger summary was cut off at its budget, and only on Haiku was search cheaper on every measure (on Sonnet it cost more per question but less per correct answer). REPORT.md adds paired `search` − summary intervals by cycle and wrong/stale answers among committed answers, both labelled as added after the plan (PLAN.md, Deviations); the ledger is gzipped, the search cache evicts old files, and this file moved to `docs/process/` (#126)
- The repository is public, and the `plan-frozen` tag ruleset is applied, so the tag can't be deleted or moved (#46)
- README: the "Does it help?" section also gives the `claude-opus-5-5` scores, checked like the other numbers, since a stronger reader is the obvious objection (#119)
- Third-model run on `claude-opus-5-5` at effort `high`, an extra added after the plan: the Sonnet run's four arms on all 48 cases, 1,536 questions, every answer usable, $49.06 against a $48.26 estimate; the report shows it beside the other two models and it decides no hypothesis ([third-model run](../third-model-run.md)) (#117)
- [README](../../README.md) leads with the plugin: what it does and why, install, the headline result and chart as the test behind it, a real session, then the experiment's detail; the repository and package descriptions lead with the plugin too (#115)
- Pre-publication check: a [NOTICE](../../NOTICE) and the Apache 2.0 text in `LICENSES/` for the CompactBench text in the summaries and traces, a contact line in the README, and the `plan-frozen` tag ruleset kept in `.github/rulesets/` (GitHub refuses rulesets on a private free repository) (#35)
- The source distribution holds only the tool's source, the tests and the readme and licence files, about 160 KB instead of 33 MB with `results/` and `data/`; a test builds it and checks its files and size (#113)
- [README](../../README.md): the finding and the main chart first, then the six arms, the four hypotheses with their numbers, one gallery trace, how to rerun the analysis for free and the models under a cap, what it cost, and the tool with its install, a real session and its limits (#34)
- The trial session rerun with the hook's final line: in two of three sessions the agent searched once after the compaction and answered correctly; in the third it offered to search but asked first, because the user had told the compaction to drop those details ([trial session](../trial-session.md)) (#104)
- Claude Code plugin in `plugin/`, installable from the repo's marketplace: the bundled `backread` command, a skill on when to search, and a hook that adds one line after each compaction naming this session's transcript; its wording is the `search` arm's neutral tool sentence, adapted for Claude Code ([plugin](../plugin.md)) (#32)
- `REPORT.md`'s prose: the headline, method, what each verdict means, cost (with the ledger-vs-traced gap explained, now printed by the `spend` block), the second model, the tool, limitations and next steps; it names `search`, not `search-nudged`, as the arm to ship (#27)
- The five gallery picks, one per pattern, each the first candidate to meet a stated condition, rendered in `results/gallery.md`; picks now carry a `picked` sentence beside `why` ([gallery](../gallery.md#the-five-picks)) (#26)
- `make report` regenerates every number, table and chart: `REPORT.md` holds generated blocks (results with intervals, verdicts, cost, ledger spend, chart links, gallery) between `<!-- generated:NAME -->` markers that the report rewrites, with prose outside; the tables, charts and summary are committed, and `make verify` fails if `make report` would change them. The flip rate now sits next to every result that depends on summary state (#25)
- Second-model run on `claude-sonnet-5-5` at effort `high`: all 48 cases, 384 questions in each of `summary`, `summary-big`, `search` and `search-nudged`, every answer usable. A 2-case check came in at 0.94x its estimate, so it ran at full size; $21.41 spent against $21.09 printed before it (1.02x) ([second-model run](../second-model-run.md)) (#24)
- Main run on `claude-haiku-5-5`: all six arms on the 45 cases after the pilot's (10,146 questions), $12.43 against a $12.44 estimate, at least 99.9% usable answers in every arm; then a second `summary` run on all 48 cases under `summary-rerun-claude-haiku-5-5`, $0.55, flip rate 2.5% ([main run](../main-run.md)) (#23)
- Memories for all 48 cases at both budgets: the 45 cases after the pilot's, 450 compactor calls, $2.76 spent against a $2.69 estimate; 1,024 memories average 1,016 tokens and 4,096 memories 3,984 ([compaction notes](../compaction-notes.md)) (#22)
- The pilot's estimate survives the full run: `run` keeps a pilot-sized start's estimate in `pilot-estimate.json`, which the cost gate reads, and the gates count only the pilot's 3 cases, so recomputing `results/pilot-gates.json` after the full run resumes the pilot's directory gives the same file (PLAN.md, Deviations) (#88)
- Full run sized: the estimator recalibrated from the pilot's traces and a $2.40 Sonnet sample, projected core grid $37.09, so both runs keep all 48 cases, and the second model moves to effort `high` (PLAN.md, Deviations; [sizing](../pilot.md#sizing-the-full-run)) (#21)
- `find-traces` lists the main run's questions that fit each gallery pattern (`rescued`, `decoy`, `confident-wrong`, `big-summary-won`, `nudge-fixed-stale`) by mechanical rule, and `make report` renders the picks in `results/gallery-picks.json` as `gallery.md`, each entry linked to its trace lines ([gallery](../gallery.md)) (#26)
- `backread` finds transcripts in projects with long paths: Claude Code 2.1.327 cuts folder names past 200 characters and adds a hash of the path, and writes `--` for an emoji; backread now does the same, including Claude Code's fallback to a folder with the same prefix and a matching `cwd` (#71)
- The plugin tried in a real compacted session on Claude Code 2.1.327: after the hook's line the agent searched once and found the dropped details, with a scrubbed excerpt ([trial session](../trial-session.md)) (#33)
- Pilot on 3 cases passes all five gates: floor 0.000, ceiling 0.956, usable 100%, caching 0 misses, cost $0.80 against $0.98 ([pilot](../pilot.md)) (#20)
- The memories estimate uses the pilot's measured output per budget and input ratio, and matches the pilot spend it was fitted on within 1% (#65)
- `backread search` and `backread get`: snippets with handles from the conversation before the last compaction, the index cached until the next compaction, exit codes written for an agent ([cli](../cli.md)) (#31)
- `ceiling` caches one prefix per case, cycle and answer schema: the API caches the schema with the prompt, so list-answer questions missed the string-answer cache. The runner sends the first of each schema alone, the estimator counts one write per schema, and the caching gate is read per schema (PLAN.md, Deviations). Pilot estimate $0.98 (#68)
- Transcript parser: the conversation before the last compaction, with its subagents, as records with line handles ([what it searches](../transcript-format.md#what-backread-searches)) (#30)
- The reader estimate uses measured output per request in each arm (70 to 380 tokens, not 800), from a $0.42 calibration run on the pilot cases; the pilot estimate drops from $1.18 to $0.83 (#20)
- The run cap prices a call's prompt at twice its cl100k count (the project cap keeps the byte bound), and calls wait for others in flight instead of being refused, so 1.5x caps no longer refuse normal runs (#60)
- Memories at both budgets for the 3 pilot cases, $0.18 spent, 1.6x the estimate ([compaction notes](../compaction-notes.md)) (#19)
- Claude Code 2.1.327 transcript fixtures, scrubbed and leak-checked in CI, with the [transcript format](../transcript-format.md) (#29)
- Paid calls also stop if `plan-frozen` moves: the spend guard checks it points at the freeze commit (#58)
- `make offline` runs memories, runs, tables and charts on 2 cases with fake models, `make report` regenerates tables and charts from saved runs, and `make test` includes the offline run (#18)
- The PLAN.md freeze check fails closed: a missing or moved `plan-frozen` tag fails it (#46)
- The main chart and six supporting charts from `summary.json`, SVG and PNG, light and dark ([charts](../charts.md)) (#17)
- Grid runner with bounded concurrency, resume, ordered `ceiling` caching and the pilot-gates check, plus `make estimate` (#15)
- `memories` command: saves each memory with its tokens, usage and artifact, skips saved ones, estimates for free and pays only through the spend guard (#14)
- Metrics, hypothesis verdicts and the five pilot gates computed from traces, writing `results/summary.json`, `results/tables.md` and `results/pilot-gates.json` ([metrics](../metrics.md)) (#16)
- Seeded case order and both question sets, committed as `data/question-sets.csv` (#10)
- The six arms, with snapshot tests of each arm's exact prompt and a memory store over `data/memories/` (#13)
- Reader loop: searches capped at 3, one retry, scored and traced (#12)
- [PLAN.md](../../PLAN.md) with the frozen hypotheses, prompts, seeds and pilot gates, and the CI check that keeps it frozen (#6)
- Trace schema, writer with resume, and reader, with the [trace format](../trace-format.md) (#11)
- Prices, spend ledger, hard caps (run and project) and the cost estimator (#9)
- Model interface, scripted fake model and Anthropic client (#8)
- BM25 search module with capped snippets (#7)
- How memories are produced: calling CompactBench's compactor directly, with [compaction notes](../compaction-notes.md) (#5)

## Up Next

- Nothing scheduled. Open issues are low-priority follow-ups.

## Needs Your Decision

- None.

## Notes

- Every paid run prints its estimate first and stops at its hard cap; a project-wide ledger stops at 100 US dollars.
