# Metrics and pilot gates

Every number in the report is computed from saved [traces](trace-format.md) alone, offline, by two modules:

- `backread_exp.analyze` turns runs into `results/summary.json` and `results/tables.md`.
- `backread_exp.gates` checks the five pilot gates and writes `results/pilot-gates.json`.

The definitions are [PLAN.md](../PLAN.md)'s; this page says how they are read from a trace and what the output files hold.

## Commands

`make report` runs the analysis and then the charts over the runs in `results/runs/`, found by run id (see `backread_exp.report`), and rewrites `REPORT.md`'s generated blocks from the result. The flip rate sits next to every result that depends on summary state: hypothesis 2's verdict and recovery by state. Either module also runs on its own:

```sh
uv run python -m backread_exp.analyze --main RUN_DIR... [--summary-rerun RUN_DIR...] [--second-model RUN_DIR...] [--third-model RUN_DIR...] [--out results]
uv run python -m backread_exp.gates --pilot RUN_DIR... [--estimate-usd X] [--out results/pilot-gates.json]
```

A run can span several run directories (for example the pilot's, when its traces count toward the main run). Its traces must share one reader model and effort, and no question may appear twice. Both commands read the case order from the committed question-set manifest (`data/question-sets.csv`), so neither generates the suite or touches the network. The gates command takes the pilot's estimate from each run directory's `pilot-estimate.json` (`total_usd`, summed); `--estimate-usd` overrides it. The runner writes that file whenever it starts a run of at most 3 cases, beside `estimate.json`, which every start rewrites, so a full run that resumes the pilot's directory leaves the pilot's estimate alone. The gates count only traces of the first 3 cases in case order and print how many they left out, so recomputing them after the full run has resumed the pilot's directory gives the same file as before.

## From a trace

| Fact | Read as |
| --- | --- |
| Usable | The last reply's `stop_reason` is `end_turn` and the scorer marked the answer `answered` |
| Score | `result.score`, except that an unusable answer scores 0 and is still counted |
| Correct | Usable and scoring exactly 1 |
| Searches | Tool calls whose result isn't the reader's search-limit message; calls past the third are refused with it and are not searches |
| Tokens | `usage.input + usage.cache_write + usage.cache_read + usage.output` |
| Dollars | `usd` |
| Summary state | From the main run's `summary` trace for the same (case, cycle, question key): none for an abstention question (`expects_abstention`) or an unusable answer; else *held* if correct, *missing* if `abstained` or an empty list answer to a `multi` or `list` question, *misled* otherwise |

**Score** is the plain mean over the eight CompactBench families of each family's mean counted score, so a family with no counted result adds a 0. Point estimates are summed with exact fractions over the scorer's floats, so a family with 7 of 10 right is exactly 0.7 when compared to a gate. Rates that decide a verdict (recovery, search rate, stale-answer rate, the token ratio) are compared as exact fractions.

**Intervals** follow PLAN.md: one set of 1,000 case resamples per run from `random.Random(20261128)`, and the values at indexes 24 and 974. An interval is undefined if its statistic is undefined on any resample. Traces are sorted by case order, cycle and question key before anything is summed, so the output doesn't depend on the order traces were written in.

## `summary.json`

| Key | Holds |
| --- | --- |
| `main` | The main run (below) |
| `summary_states` | Questions per state: `held`, `missing`, `misled`, and the two kinds with none, `abstention` and `unusable` |
| `flip` | With `--summary-rerun`: `questions` with a state in both runs, how many `flipped`, the `rate`, and the same `by_family`. Otherwise null |
| `hypotheses` | One entry per hypothesis: `verdict` (`pass` or `fail`), each `conditions` entry with its `test` and whether it was `met`, and the numbers behind it |
| `second_model` | With `--second-model`: that run, with summary states taken from the main run. Otherwise null |
| `third_model` | With `--third-model`: that run, an extra added after the plan, with summary states taken from the main run. Otherwise null |
| `shared_all` | With both: per arm, the score and search rate of all three models on the questions all three answered. Otherwise null |
| `shared_questions` | With `--second-model`: per arm, the main run's and the second model's score and search rate on the questions both answered |

A run holds `model`, `effort`, `run_ids`, `cases` (in case order), `questions`, `arms`, `differences` and `cycle_differences`. Each arm holds:

| Key | Holds |
| --- | --- |
| `score` | `point`, `low`, `high` |
| `stale_rate`, `trap_rate` | `point`, `low`, `high`, the count (`stale`, `trapped`) and the pool (`questions`) |
| `wrong_among_answered` | Added after the plan. Among usable answers that aren't an abstention ("not stated", or an empty selection on a multi or list question), the share not fully correct: `point`, `low`, `high`, `wrong` and `answered` |
| `stale_among_answered` | Added after the plan. Among those answers on questions with a superseded answer, the share that were stale: `point`, `low`, `high`, `stale` and `answered` |
| `usable` | `share`, `usable`, `questions` |
| `correct` | Questions answered correctly |
| `tokens_per_question`, `usd_total`, `usd_per_question`, `usd_per_correct` | Cost; `usd_per_correct` is null with no correct answer |
| `by_cycle` | Per cycle: `questions` and `score` |
| `by_family` | Per family: `questions`, `counted` and `score` |
| `by_state` | Per summary state: `questions`, `correct`, `recovery_rate`, and for the two search arms `searched`, `search_rate`, `searches`, `search_count` |
| `without_state` | The arm's questions that have no summary state |

`differences` lists every later arm minus every earlier one, in the order `floor`, `summary`, `summary-big`, `search`, `search-nudged`, `ceiling`: entries `a`, `b`, and an estimate each for `score`, `stale_rate`, `trap_rate`, `wrong_among_answered` and `stale_among_answered`.

`cycle_differences`, added after the plan (PLAN.md, Deviations), gives `search` − `summary-big` and `search` − `summary` in score at each cycle on its own: entries `cycle`, `a`, `b`, `questions` (per arm) and a `score` estimate. Each cycle is bootstrapped separately, with the same seed and number of resamples, over the cases that have a trace at that cycle.

`tables.md` renders the same data as Markdown. Rounding happens only there.

## `pilot-gates.json`

`pass`, `harness_hash`, the pilot's `model`, `effort`, `run_ids` and `cases`, `pilot`, and per gate its `pass` and numbers. `pass` is true only if `pilot` passes and so do all five gates. `pilot` checks the run is the one PLAN.md describes: `claude-haiku-5-5` at effort `high`, and every arm on exactly the main set for the first 3 cases in case order (`by_arm` counts each arm's `missing` and `extra` questions). The estimate must be above zero. The command refuses, writing nothing, when any pilot run directory's `run.json` records a harness hash other than the checkout's, so a gates file never carries the current hash for traces made by other code.

| Gate | Passes when | Numbers |
| --- | --- | --- |
| `floor` | `floor` scores at most 0.10 | `score`, `max` |
| `ceiling` | `ceiling` scores at least 0.88, every family at least 0.70 | `score`, `min`, `family_scores`, `family_min` |
| `usable` | Every one of the six arms has at least 95% usable answers; an arm with no traces fails | `by_arm` counts, `min_share` |
| `caching` | Within each case, cycle and answer schema (each schema is its own cached prefix), `ceiling` questions taken in the order they started, every request but the very first (retries included) reports `cache_read_input_tokens` above zero | `requests_checked`, `without_cache_read` |
| `cost` | The sum of the pilot traces' `usd` is between the estimate ÷ 1.5 and the estimate × 1.5, inclusive | `estimate_usd`, `measured_usd`, `low_usd`, `high_usd` |

**Harness hash.** `gates.harness_hash()` is the SHA-256 of the files that decide what a reader is sent and how its answer is scored and saved, listed in `gates.HARNESS_FILES`: the arms (which hold the prompts), memory production, the reader loop, the model client, search, the runner, the dataset loader, the question sets and their manifest, scoring and traces. Changing analysis, costing or charts leaves it unchanged. `gates.gates_passed(path, harness_hash())` is what the runner checks before running more than the pilot.
