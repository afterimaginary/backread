# Second-model run

The second-model run asked every second-model-set question for all 48 cases on `claude-sonnet-5-5` at effort `high`, in `summary`, `summary-big`, `search` and `search-nudged`: cycle 4 only, one seeded question per family, 8 per case, 384 per arm and 1,536 in all. Effort `high` instead of the Reader table's `medium` is recorded in PLAN.md's Deviations ([sizing](pilot.md#sonnet-sample)). The harness is the one the pilot passed on (`1398cda76bb2…`). Analysis is left to the report.

It ran in two steps under one run id, as the issue asks: 2 cases first, to check dollars per question against the estimate, then the rest by resuming the same directory.

| | 2-case check | Full run (the 1,472 after the check) |
| --- | --- | --- |
| Run | `results/runs/second-model-claude-sonnet-5-5` | the same directory, resumed |
| Estimate printed before the run | $0.87 | $20.22 still to run ($21.09 for the whole run) |
| Run cap | `--max-usd 1.31` (1.5x the estimate) | `--max-usd 31.95`: 1.5x the sized $21.30, as [set before the run](pilot.md#before-the-full-run), which counts the check's spend too. 1.5x the printed whole-run $21.09 would have been $31.64 |
| Measured (sum of the traces) | $0.818 | $20.591 |
| Measured / estimate | 0.94 | 1.02 |

The check came in at 0.94x, inside the 1.5x the issue allows, so the run continued at full size and the sizing rule shrank nothing. The whole run cost **$21.408** against the $21.09 printed before it (1.02x) and the $21.30 it was sized at in [#21](pilot.md#projected-core-grid) (1.01x). The issue's first figure, about $19, came before the pilot, from the estimator's first assumptions at effort `medium`; #21 measured Sonnet in a paid sample, moved it to `high` and sized it at $21.30. The ledger holds 2,600 entries under `second-model-claude-sonnet-5-5`, one per request, summing to the same $21.408, and none of them is an upper bound. Neither step came near its cap.

Both steps ran between 06:58 and 07:09 UTC on 2026-11-27, at the default concurrency. The project ledger held $21.54 before the full run and $42.13 after it, the main run and the second `summary` run included.

`run.json` records commit `1ef2200`, where the check started; a resume doesn't rewrite it. The full run started from the next commit, which only adds the check's results. Because the check started with no more than 3 cases, the runner also wrote `pilot-estimate.json` in this directory, holding the check's $0.87. Only the main run's pilot gates read that file, so nothing reads it here.

## By arm

| arm | questions | usable | measured | estimate | ratio | requests / q | tool calls / q | output / request |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| summary | 384 | 384 | $1.918 | $1.881 | 1.02 | 1.00 | 0.00 | 59 |
| summary-big | 384 | 384 | $5.832 | $6.012 | 0.97 | 1.00 | 0.00 | 105 |
| search | 384 | 384 | $6.080 | $5.870 | 1.04 | 2.17 | 1.99 | 107 |
| search-nudged | 384 | 384 | $7.578 | $7.332 | 1.03 | 2.60 | 2.94 | 111 |
| **total** | 1,536 | 1,536 | $21.408 | $21.09 | 1.02 | 1.69 | 1.23 | 101 |

The estimate is the whole-run estimate in `estimate.json`. Every answer is usable: every question's last reply ended with `end_turn`, and none was a refusal or hit `max_tokens`.

Compared with the Sonnet sample at `high` the estimate was built from (24 questions per arm on the pilot's 3 cases), both search arms took slightly more requests per question (2.17 against 2.08, and 2.60 against 2.54), which is where their 3% to 4% comes from. Output per request moved more but costs little: input is about 88% of Sonnet's spend here ($18.78 of $21.41). `summary` wrote 59 tokens per request against the sample's 37, and `summary-big` 105 against 140.
