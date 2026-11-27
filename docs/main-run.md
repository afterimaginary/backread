# Main run

The main run asked every main-set question for all 48 cases in all six arms on `claude-haiku-5-5` at effort `high`, 10,812 questions in all. The [pilot](pilot.md)'s 666 count toward it, since the harness is unchanged since the pilot passed (`1398cda76bb2…`). The run resumed the pilot's run directory and asked the other 10,146. A second `summary` run then asked all 1,802 of that arm's questions again under its own run id, for the flip rate. Both runs ran from commit `1ef2200`. Their analysis is left to the report.

| | Main run (the 10,146 after the pilot) | Second `summary` run |
| --- | --- | --- |
| Run | `results/runs/main-claude-haiku-5-5` | `results/runs/summary-rerun-claude-haiku-5-5` |
| Ran | 2026-11-27, 05:51 to 06:45 UTC | 2026-11-27, 06:46 to 06:52 UTC |
| Estimate printed before the run | $12.44 still to run ($13.37 for the whole run, pilot included) | $0.55 |
| Run cap | `--max-usd 19.62`: 1.5x the sized $12.54, plus the pilot's $0.805 the cap already counts | `--max-usd 0.84` (1.5x the estimate, rounded up) |
| Measured (sum of the traces) | $12.430 | $0.554 |
| Billed (the ledger) | $12.430 | $0.554 |
| Measured / estimate | 1.00 | 1.00 |

The issue's first figure, about $11.50, came before the pilot. Sizing after the pilot projected $12.54 for the questions still to run ([sizing](pilot.md#projected-core-grid)), and the main run's cap was set from that figure, as sizing settled. The memories for the 45 cases after the pilot's were made after the sizing (#22), so the sizing assumed their length, while the printed estimate counted the saved memories and came to $12.44. A cap from the printed figure would have been $19.47 instead of $19.62. Neither cap was approached.

The whole main run, pilot included, cost $13.23. With the second `summary` run, the project ledger now holds $20.73.

`run.json` in the main run's directory still records the pilot's commit (`41ca53b…-dirty`), since a resume doesn't rewrite it. The second `summary` run records `1ef2200…-dirty` because the ledger held the main run's entries, not yet committed, not because the code differed.

## By arm

The estimate for the questions still to run is the whole-run estimate in `estimate.json` minus the recalibrated estimate for the pilot's questions ([sizing](pilot.md#what-the-estimator-assumes-now)).

| arm | questions | usable | measured | estimate | ratio |
| --- | ---: | ---: | ---: | ---: | ---: |
| floor | 1,691 | 1,690 | $0.148 | $0.148 | 1.00 |
| summary | 1,691 | 1,691 | $0.521 | $0.520 | 1.00 |
| summary-big | 1,691 | 1,691 | $1.326 | $1.322 | 1.00 |
| search | 1,691 | 1,691 | $1.215 | $1.139 | 1.07 |
| search-nudged | 1,691 | 1,691 | $1.927 | $1.906 | 1.01 |
| ceiling | 1,691 | 1,691 | $7.295 | $7.404 | 0.99 |
| **total** | 10,146 | 10,145 | $12.430 | $12.44 | 1.00 |

Over all 48 cases every arm has at least 99.9% usable answers: one `floor` answer of 1,802 is unusable, and every other arm has none. The second `summary` run has 1,802 usable answers out of 1,802. `search` searched more often than in the pilot: 0.72 tool rounds per question against the pilot's 0.61, which is where its 7% comes from. `search-nudged` held close to the pilot (1.66 against 1.62).

## Caching

`ceiling` sends the first request of each case, cycle and answer schema alone, and the rest after it. On the 45 cases after the pilot that is 180 prefixes (45 × 2 cycles × 2 schemas). Exactly 180 of the 1,691 `ceiling` requests wrote the cache, and every other request read it.

## The pilot's gates

Recomputing the gates after the full run (`python -m backread_exp.gates --pilot results/runs/main-claude-haiku-5-5`) gives a file identical to [`results/pilot-gates.json`](../results/pilot-gates.json): they count only the first 3 cases' traces and read the pilot's estimate from `pilot-estimate.json` (#88).

## Flip rate

43 of the 1,694 questions with a summary state in both runs (2.5%) have a different state in the second run.
