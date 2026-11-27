# Pilot

The pilot ran all six arms on the main question set for the first 3 cases in case order (111 questions per arm), on `claude-haiku-5-5` at effort `high`. It passes all five gates. The full run may start on the harness it ran with (`1398cda76bb2…`, recorded in [`results/pilot-gates.json`](../results/pilot-gates.json)). After the pilot, the full run was sized at 48 cases for both runs, projected at $37.09 ([sizing](#sizing-the-full-run)).

| | |
| --- | --- |
| Run | `results/runs/main-claude-haiku-5-5`, from commit `41ca53b` |
| Estimate printed before the run | $0.976 |
| Run cap | $1.47 (1.5x the estimate, rounded up) for this run's own spend; see [the interruption](#the-run-was-interrupted-once) |
| Measured (the cost gate: sum of the traces) | $0.804 |
| Billed (the ledger) | $0.805 |

## Gates

| Gate | Threshold | Result | |
| --- | --- | --- | --- |
| Floor | `floor` scores at most 0.10 | 0.000 | pass |
| Ceiling | `ceiling` scores at least 0.88, no family below 0.70 | 0.956, lowest family `conditional_scope` 0.800 | pass |
| Usable | at least 95% usable answers in every arm | 100% in every arm | pass |
| Caching | every `ceiling` request after the first per case, cycle and answer schema reads the cache | 99 requests checked, 0 without a cache read | pass |
| Cost | measured between estimate / 1.5 and estimate × 1.5 ($0.651 to $1.464) | $0.804, 0.82x | pass |

Two gate readings are recorded in PLAN.md's Deviations. The caching gate is read per answer schema, because the API caches each question's answer schema with the prompt. The estimator's reader output was calibrated before the pilot with a paid run on the pilot's own cases, which makes the cost gate a weaker test of the estimator.

## Per arm

Tokens are per question, summed over a question's requests. Dollars are measured against the estimate saved in the run's `pilot-estimate.json`. Scores are the plan's headline score (the mean of the eight family means), for orientation only.

| arm | requests | input / q | cache write / q | cache read / q | output / q | searches / q | measured | estimate | ratio | score |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| floor | 111 | 532 | 0 | 0 | 70 | 0.00 | $0.010 ($0.00009/q) | $0.010 ($0.00009/q) | 1.01 | 0.000 |
| summary | 111 | 2,208 | 0 | 0 | 174 | 0.00 | $0.034 ($0.00031/q) | $0.033 ($0.00030/q) | 1.03 | 0.492 |
| summary-big | 111 | 6,998 | 0 | 0 | 215 | 0.00 | $0.090 ($0.00081/q) | $0.092 ($0.00083/q) | 0.97 | 0.747 |
| search | 179 | 4,786 | 0 | 0 | 389 | 1.00 | $0.075 ($0.00067/q) | $0.095 ($0.00086/q) | 0.79 | 0.821 |
| search-nudged | 291 | 8,689 | 0 | 0 | 530 | 2.72 | $0.126 ($0.00113/q) | $0.151 ($0.00136/q) | 0.83 | 0.881 |
| ceiling | 111 | 149 | 3,619 | 71,994 | 407 | 0.00 | $0.470 ($0.00424/q) | $0.595 ($0.00536/q) | 0.79 | 0.956 |
| total | 914 | | | | | | $0.804 | $0.976 | 0.82 | |

The estimate's assumptions per question:

| arm | input | cache write | cache read | output |
| --- | ---: | ---: | ---: | ---: |
| floor | 523 | 0 | 0 | 70 |
| summary | 2,199 | 0 | 0 | 160 |
| summary-big | 6,989 | 0 | 0 | 260 |
| search | 6,052 | 0 | 0 | 500 |
| search-nudged | 10,296 | 0 | 0 | 660 |
| ceiling | 523 | 8,051 | 67,178 | 380 |

Prompts match closely in the arms without search. The search arms send fewer requests than assumed (1.6 and 2.6 per question against 2 and 3), so their input is lower. `ceiling` wrote less cache than assumed, as explained next.

### `ceiling` started with a warm cache

This run started 77 seconds after the [superseded first pilot](#superseded-first-pilot) finished. Seven of its twelve cached prefixes (case, cycle and answer schema) were still in the cache from that run. Their first requests read the cache instead of writing it, which is why cache writes per question are 3,619 here against 8,093 in the first pilot. Had those seven been written, the run would have cost about $0.105 more: $0.909, 0.93x the estimate, still inside the gate.

### The run was interrupted once

The run cap then counted every ledger entry under the run id. The superseded first pilot had used the same id, `main-claude-haiku-5-5`, and its $0.905 counted against this run's $1.47 cap. So the run stopped after 495 of 666 questions, having spent $0.456 itself. That includes two requests that were in flight when it stopped and left no trace, $0.0006 together. Their questions were asked again after the resume, which is why billed spend ($0.805) is a little above the traces' sum ($0.804). It was resumed within a minute with `--max-usd 2.37`, the first pilot's $0.905 plus this run's $1.47, so its own spend was still capped at 1.5x the estimate. The resume finished the remaining 171 questions for $0.349. Four `ceiling` requests after the resume wrote the cache, for case …b308a0, cycles 0 and 4, both schemas. Each was the first request of its prefix. Every later request read it, and the caching gate covers both parts. The resume rewrote `estimate.json` with the same whole-run estimate, $0.976. The run's commit is recorded as `41ca53b…-dirty` because the ledger had uncommitted entries, not because of code changes.

## `summary` against CompactBench

Orientation only, not a gate. The `summary` arm reads the 1,024-token memory from CompactBench's compactor.

| cycle | questions | this pilot | CompactBench published |
| --- | ---: | ---: | ---: |
| 0 | 54 | 0.655 | 0.73 |
| 4 | 57 | 0.330 | 0.39 |

Both are a little below the published figures, and they drop by about the same amount from cycle 0 to cycle 4. Three cases make this a rough comparison.

## Superseded first pilot

The first pilot (`results/runs/pilot-1-69c269f`, with its own [`pilot-gates.json`](../results/runs/pilot-1-69c269f/pilot-gates.json)) ran from commit `69c269f`. It also passed every gate: floor 0.000; ceiling 0.971 with lowest family `buried_constraint` 0.911; usable at least 99.1% in every arm; caching 99 requests, 0 misses; cost $0.905, 0.93x the estimate. Before the full run, a change to the runner's error handling (`run.py`, a harness file) merged. It doesn't change a run that has no errors, but it changes the harness hash, so the pilot was run again on the new harness. The first pilot's traces are kept for the record, and nothing reuses them.

| arm | measured | estimate | ratio | score |
| --- | ---: | ---: | ---: | ---: |
| floor | $0.010 | $0.010 | 1.01 | 0.000 |
| summary | $0.034 | $0.033 | 1.03 | 0.498 |
| summary-big | $0.089 | $0.092 | 0.97 | 0.729 |
| search | $0.077 | $0.095 | 0.81 | 0.874 |
| search-nudged | $0.125 | $0.151 | 0.83 | 0.870 |
| ceiling | $0.569 | $0.595 | 0.96 | 0.971 |
| total | $0.905 | $0.976 | 0.93 | |

`summary` in the first pilot scored 0.682 at cycle 0 and 0.315 at cycle 4.

## Sizing the full run

After the pilot the estimator was recalibrated from its traces, a paid sample measured Sonnet, and the sizing rule was applied. Both runs keep all 48 cases, and the second model moves to effort `high`. Both are recorded in PLAN.md's Deviations.

### What the estimator assumes now

Prompts are counted with the free token-counting endpoint, as before. What can't be counted is now measured per model and effort (`backread_exp.cost.ASSUMPTIONS`), and tests check each number against the traces it came from.

| | before the pilot | from the pilot |
| --- | --- | --- |
| Output per request: floor, summary, summary-big, search, search-nudged, ceiling | 70, 160, 260, 250, 220, 380 | 70, 174, 215, 241, 202, 407 |
| Tool rounds per question in `search` | always 1 | 0 to 3, as measured: 55, 45, 10 and 1 of 111 questions (0.61 on average) |
| Tool rounds per question in `search-nudged` | always 2 | 1 to 4, as measured: 46, 62, 2 and 1 of 111 (1.62 on average) |
| Tokens a tool round adds to the next request, beyond the reply | 550 | 507 |
| Reader tokens per `cl100k_base` token of a memory not made yet | 1.3 | 1.65 |

Given the pilot's real prompts, the recalibrated estimate reproduces what each arm cost:

| arm | estimate | measured | ratio |
| --- | ---: | ---: | ---: |
| floor | $0.010 | $0.010 | 1.01 |
| summary | $0.034 | $0.034 | 1.00 |
| summary-big | $0.090 | $0.090 | 1.00 |
| search | $0.075 | $0.075 | 1.00 |
| search-nudged | $0.125 | $0.126 | 1.01 |
| ceiling | $0.599 | $0.470 | 0.79 |
| total | $0.931 | $0.804 | 0.86 |

`ceiling` is the exception because the pilot started with [a warm cache](#ceiling-started-with-a-warm-cache). With those seven prefixes written, it would have cost about $0.575 (0.96x). The estimate was fitted to these traces, so this checks the arithmetic, not how well it predicts new cases.

### Sonnet sample

The plan projects the second model from Haiku's tokens priced at Sonnet's rates, and Sonnet's own output had never been measured. So a paid sample ran Sonnet on its four arms, on the second-model question set of the pilot's 3 cases (24 questions per arm), at both efforts: $1.10 at `medium` and $1.31 at `high`, $2.40 together, against an estimate of $1.62 each made with Haiku's output. Its traces are in `results/calibration/reader-sonnet-medium` and `results/calibration/reader-sonnet-high`. They are not part of any run. Both ran from commit `26c1d66`. The `high` sample records it as `26c1d66…-dirty` because the ledger held the `medium` sample's entries, not yet committed, not because the code differed.

| arm | medium: $ / q | output / request | requests / q | high: $ / q | output / request | requests / q | Haiku pilot: output / request | requests / q |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| summary | $0.0045 | 14 | 1.00 | $0.0047 | 37 | 1.00 | 174 | 1.00 |
| summary-big | $0.0147 | 41 | 1.00 | $0.0157 | 140 | 1.00 | 215 | 1.00 |
| search | $0.0123 | 75 | 1.92 | $0.0151 | 120 | 2.08 | 241 | 1.61 |
| search-nudged | $0.0141 | 74 | 2.12 | $0.0188 | 114 | 2.54 | 202 | 2.62 |

Sonnet writes far less than Haiku, thinking included, and searches more often under the neutral prompt. Input dominates its cost, so the effort setting moves the total by under a fifth. Sonnet's token counts match Haiku's on the same prompts.

**Effort: `high`.** At 48 cases the second-model run projects $21.30 at `high` against $18.02 at `medium`. At `medium` Sonnet barely thinks, and at `high` both runs use the same effort, so the comparison between them varies only the model. The decision uses cost and output only, not the sample's scores.

### Projected core grid

From `make estimate` with the token-counting endpoint, at 48 cases for both runs:

| part | questions | projected |
| --- | ---: | ---: |
| Main run, the questions the pilot didn't ask (the pilot's 666 count toward it) | 10,146 | $12.54 |
| Second `summary` run, every case | 1,802 | $0.56 |
| Second-model run, `high` | 1,536 | $21.30 |
| Memories still to make, both budgets, 45 cases | | $2.68 |
| **Core grid** | | **$37.09** |

That is under the $60 threshold, so the sizing rule shrinks nothing. `ceiling` is $7.40 of the main run: 22 of the 90 case and cycle prompts still to run are over Haiku's 100,000-token tier, and the estimate counts and prices each one exactly. At `medium` the core grid would be $33.81. Following the plan's rule for the second-model projection (Haiku's tokens at Sonnet's rates) gives $22.44 instead of $21.30, which changes nothing.

How sure these numbers are:

- **Main run.** The output and search figures come from 111 questions per arm on 3 cases, and the prompts are counted exactly, so the main error is how far the other 45 cases' answers differ from the pilot's. The 1.5x run cap covers that easily.
- **Second-model run.** It rests on 24 questions per arm, so it is less certain. #24 runs 2 cases first, expected to cost about $0.89, and continues only within 1.5x of the estimate.
- **The run cap's prompt bound.** The run cap prices each prompt at twice its `cl100k_base` count (#60). A free token-counting check of every case's `ceiling` prompt at cycles 0 and 4 (96 prompts, up to 104,144 tokens) found real prompts at 68% to 71% of that bound. Memories run 1.6 to 1.73 reader tokens per `cl100k_base` token. The guard checks every request against the bound and stops the run if one exceeds it. None did in the pilot or the Sonnet samples.

## Before the full run

- **Run id spend.** The ledger holds $1.709 under `main-claude-haiku-5-5`, and $0.905 of that is the superseded first pilot's. The run cap counted all of it when the pilot ran. It now counts only spend made since the run directory was created (`created_at` in its `run.json`, 03:52:26 UTC here), which splits the ledger exactly: the first pilot's 916 entries ($0.905) are all earlier, this run's 916 ($0.805) all later. A full run that resumes this run id starts with $0.805 counted against its `--max-usd`.
- **The first pilot's traces share the run id.** The traces in `results/runs/pilot-1-69c269f` still carry `run_id: main-claude-haiku-5-5`. Reports find runs by directory name (`main-*`), so they leave it out. Loading both directories as one run fails with duplicate traces.
- **The pilot's estimate.** The full run resumes this run directory and rewrites its `estimate.json` with the 48-case estimate. The pilot's printed estimate, $0.976, is kept in `pilot-estimate.json`, which the cost gate reads, and the gates count only the first 3 cases' traces, so recomputing `results/pilot-gates.json` after the full run gives the same file. `pilot-estimate.json` was added to both pilot directories by copying their `estimate.json`, which still held the pilot's estimate (#88).
- **Caps for the full runs.** `run` prints the whole run's estimate and then what is still to run. Set `--max-usd` from the still-to-run figure. For the main run that is 1.5 × $12.54 = $18.81, plus the $0.805 the cap already counts for `main-claude-haiku-5-5`: `--max-usd 19.62`. For the second-model run it is 1.5 × $21.30 = $31.95.
