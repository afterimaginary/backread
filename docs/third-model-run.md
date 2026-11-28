# Third-model run

An extra added after the plan ([PLAN.md, Deviations](../PLAN.md#deviations)): the [second-model run](second-model-run.md) again on `claude-opus-5-5` at effort `high`. Every second-model-set question for all 48 cases, in `summary`, `summary-big`, `search` and `search-nudged`: cycle 4 only, one seeded question per family, 8 per case, 384 per arm and 1,536 in all. It decides no hypothesis. The harness is the one the pilot passed on (`1398cda76bb2…`); no harness file changed. Analysis is left to the [report](../REPORT.md#third-model).

Opus is priced at $4 and $20 per million input and output tokens, cache reads at $0.20 and cache writes at $5, in `backread_exp.cost.PRICES`.

## Calibration

The estimator's Opus numbers come from a paid sample: the second-model set on the pilot's 3 cases at `high`, 24 questions per arm, $2.96 against the $2.83 the estimator gave with Haiku's output ([traces](../results/calibration/reader-opus-high)). Opus wrote 71, 104, 94 and 92 output tokens per request in `summary`, `summary-big`, `search` and `search-nudged`, and each search round added 304 tokens to the next request. With those the estimate for the whole run came to **$48.26**, under the $50 the owner set as the line above which to stop and report instead of running.

## The run

It ran in two steps under one run id, `third-model-claude-opus-5-5`, as the Sonnet run did: 2 cases first, then the rest by resuming the same directory.

| | 2-case check | Rest (the 1,472 after the check) |
| --- | --- | --- |
| Estimate printed before the run | $1.99 | $46.27 still to run ($48.26 for the whole run) |
| Run cap | `--max-usd 3.50` | `--max-usd 52`, which counts the check's spend too |
| Measured | $1.949 | $47.111 |
| Measured / estimate | 0.98 | 1.02 |

The whole run cost **$49.06** against the $48.26 printed before it (1.02x). The ledger holds 3,083 entries under `third-model-claude-opus-5-5`, one per request, summing to the same $49.06. With the calibration sample the project ledger stands at $94.16, under its $100 cap. Both steps ran at the default concurrency; the full step took about 15 minutes.

## By arm

| arm | questions | usable | measured | requests / q | output / request |
| --- | ---: | ---: | ---: | ---: | ---: |
| summary | 384 | 384 | $3.855 | 1.00 | 61 |
| summary-big | 384 | 384 | $11.697 | 1.00 | 110 |
| search | 384 | 384 | $15.611 | 2.83 | 93 |
| search-nudged | 384 | 384 | $17.896 | 3.20 | 88 |
| **total** | 1,536 | 1,536 | $49.059 | | |

Every answer is usable: every question's last reply ended with `end_turn`. The estimate by arm was $4.02, $11.75, $14.81 and $17.68. Opus searched more than the sample showed (2.83 requests per `search` question against 2.71 in the sample), which is where the extra cost over the estimate comes from.
