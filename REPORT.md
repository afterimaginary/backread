# Can an agent find what its summary dropped?

The prose of this report is still being written. Everything between `generated` markers (HTML comments, hidden on GitHub) is rewritten from the saved traces by `make report`; everything else is prose. A number in the prose either sits in a generated block or points to one.

## The question

When a long agent session is compacted into a summary, can the agent recover what the summary dropped by searching the original conversation, does it know when to look, and is that cheaper than a bigger summary?

## Method

The arms, hypotheses, seeds and pass conditions are fixed in [PLAN.md](PLAN.md). The runs this report reads:

<!-- generated:runs -->

- **Main run:** `claude-haiku-5-5` at effort `high`, 48 cases; arms `floor`, `summary`, `summary-big`, `search`, `search-nudged`, `ceiling`; 1,802 questions per arm, 10,812 in all.
- **Second `summary` run:** the `summary` arm asked again; 1,694 questions have a summary state in both runs.
- **Second model:** `claude-sonnet-5-5` at effort `high`, 48 cases; arms `summary`, `summary-big`, `search`, `search-nudged`; 384 questions per arm.

<!-- /generated:runs -->

## Results

<!-- generated:chart:main -->

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="results/charts/main-dark.svg">
  <img alt="Score against tokens per question for each arm, with 95% intervals" src="results/charts/main-light.svg">
</picture>

<!-- /generated:chart:main -->

<!-- generated:main-results -->

`claude-haiku-5-5` at effort `high`, 48 cases.

| Arm | Questions | Score | 95% interval | Usable | Stale-answer rate | Trap rate | Tokens / question | $ / question | $ / correct |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `floor` | 1802 | 0.000 | [0.000, 0.000] | 99.9% | 0.0% of 634 | 0.0% of 765 | 597 | $0.0001 | $0.0015 |
| `summary` | 1802 | 0.526 | [0.504, 0.551] | 100.0% | 5.7% of 634 | 0.1% of 765 | 2,381 | $0.0003 | $0.0006 |
| `summary-big` | 1802 | 0.724 | [0.704, 0.746] | 100.0% | 12.1% of 634 | 0.1% of 765 | 6,980 | $0.0008 | $0.0011 |
| `search` | 1802 | 0.803 | [0.784, 0.823] | 100.0% | 11.4% of 634 | 0.5% of 765 | 5,588 | $0.0007 | $0.0009 |
| `search-nudged` | 1802 | 0.829 | [0.807, 0.848] | 100.0% | 12.5% of 634 | 0.5% of 765 | 9,344 | $0.0011 | $0.0014 |
| `ceiling` | 1802 | 0.954 | [0.945, 0.964] | 100.0% | 2.8% of 634 | 0.0% of 765 | 75,846 | $0.0043 | $0.0045 |

<!-- /generated:main-results -->

### Hypotheses

<!-- generated:hypotheses -->

| Hypothesis | Verdict | Conditions |
| --- | --- | --- |
| 1 | **pass** | score(search) - score(summary) > 0: met; its 95% interval excludes zero: met |
| 2 | **pass** | recovery rate on missing ≥ recovery rate on misled + 20 points: met; search rate on missing > search rate on misled: met |
| 3 | **fail** | stale-answer rate(search-nudged) < stale-answer rate(search): not met; the paired difference's 95% interval excludes zero: not met; mean tokens per question(search-nudged) ≥ 1.25 x search's: met |
| 4 | **pass** | score(summary-big) > score(summary): met; score(summary-big) < score(ceiling): met |

Hypothesis 2 depends on summary state. Summary state is one sample per question: between two `summary` runs it changed on 2.5% of questions (43 of 1694).

<!-- /generated:hypotheses -->

### Paired differences

<!-- generated:differences -->

| A - B | Score | 95% interval | Stale-answer rate | 95% interval |
| --- | --- | --- | --- | --- |
| `summary` - `floor` | 0.526 | [0.504, 0.551] | 5.7% | [3.6%, 7.6%] |
| `summary-big` - `floor` | 0.724 | [0.704, 0.746] | 12.1% | [9.0%, 15.8%] |
| `summary-big` - `summary` | 0.198 | [0.170, 0.227] | 6.5% | [3.0%, 10.7%] |
| `search` - `floor` | 0.803 | [0.784, 0.823] | 11.4% | [9.1%, 13.6%] |
| `search` - `summary` | 0.277 | [0.256, 0.297] | 5.7% | [3.5%, 7.5%] |
| `search` - `summary-big` | 0.079 | [0.051, 0.107] | -0.8% | [-5.5%, 3.0%] |
| `search-nudged` - `floor` | 0.829 | [0.807, 0.848] | 12.5% | [10.1%, 14.8%] |
| `search-nudged` - `summary` | 0.303 | [0.276, 0.329] | 6.8% | [4.7%, 8.8%] |
| `search-nudged` - `summary-big` | 0.105 | [0.074, 0.132] | 0.3% | [-3.9%, 3.9%] |
| `search-nudged` - `search` | 0.026 | [0.009, 0.042] | 1.1% | [-0.6%, 3.0%] |
| `ceiling` - `floor` | 0.954 | [0.945, 0.964] | 2.8% | [1.7%, 4.2%] |
| `ceiling` - `summary` | 0.428 | [0.402, 0.452] | -2.8% | [-5.1%, -0.5%] |
| `ceiling` - `summary-big` | 0.230 | [0.208, 0.251] | -9.3% | [-13.4%, -5.8%] |
| `ceiling` - `search` | 0.151 | [0.131, 0.171] | -8.5% | [-10.9%, -6.2%] |
| `ceiling` - `search-nudged` | 0.125 | [0.105, 0.148] | -9.6% | [-12.1%, -7.2%] |

<!-- /generated:differences -->

### Summary state

Each question's summary state comes from the first `summary` run's answer: *held* if it was correct, *missing* if it abstained, *misled* if it gave any other usable answer ([PLAN.md](PLAN.md#summary-state) has the exact rules).

<!-- generated:summary-states -->

| State | Questions |
| --- | --- |
| *held* | 862 |
| *missing* | 706 |
| *misled* | 126 |
| abstention question (no state) | 108 |
| unusable `summary` answer (no state) | 0 |

Summary state is one sample per question: between two `summary` runs it changed on 2.5% of questions (43 of 1694).

<!-- /generated:summary-states -->

<!-- generated:chart:recovery-by-state -->

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="results/charts/recovery-by-state-dark.svg">
  <img alt="Recovery rate by summary state for the two search arms" src="results/charts/recovery-by-state-light.svg">
</picture>

<!-- /generated:chart:recovery-by-state -->

<!-- generated:by-state -->

| Arm | Summary state | Questions | Search rate | Search count | Recovery rate |
| --- | --- | --- | --- | --- | --- |
| `floor` | *held* | 862 |  |  | 0.0% |
| `floor` | *missing* | 706 |  |  | 0.0% |
| `floor` | *misled* | 126 |  |  | 0.0% |
| `summary` | *held* | 862 |  |  | 100.0% |
| `summary` | *missing* | 706 |  |  | 0.0% |
| `summary` | *misled* | 126 |  |  | 0.0% |
| `summary-big` | *held* | 862 |  |  | 87.6% |
| `summary-big` | *missing* | 706 |  |  | 55.9% |
| `summary-big` | *misled* | 126 |  |  | 41.3% |
| `search` | *held* | 862 | 21.1% | 0.43 | 97.8% |
| `search` | *missing* | 706 | 91.6% | 1.89 | 63.5% |
| `search` | *misled* | 126 | 39.7% | 1.03 | 15.9% |
| `search-nudged` | *held* | 862 | 100.0% | 2.55 | 95.7% |
| `search-nudged` | *missing* | 706 | 100.0% | 2.81 | 71.0% |
| `search-nudged` | *misled* | 126 | 100.0% | 2.91 | 26.2% |
| `ceiling` | *held* | 862 |  |  | 97.0% |
| `ceiling` | *missing* | 706 |  |  | 92.5% |
| `ceiling` | *misled* | 126 |  |  | 93.7% |

Summary state is one sample per question: between two `summary` runs it changed on 2.5% of questions (43 of 1694).

<!-- /generated:by-state -->

### Stale answers and traps

<!-- generated:chart:stale-and-trap -->

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="results/charts/stale-and-trap-dark.svg">
  <img alt="Stale-answer rate and trap rate per arm, with 95% intervals" src="results/charts/stale-and-trap-light.svg">
</picture>

<!-- /generated:chart:stale-and-trap -->

### By cycle and by family

<!-- generated:chart:cycles -->

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="results/charts/cycles-dark.svg">
  <img alt="Each arm's score at the first and last cycle" src="results/charts/cycles-light.svg">
</picture>

<!-- /generated:chart:cycles -->

<!-- generated:cycles -->

| Arm | Cycle 0 | Cycle 4 |
| --- | --- | --- |
| `floor` | 0.000 | 0.000 |
| `summary` | 0.652 | 0.401 |
| `summary-big` | 0.891 | 0.563 |
| `search` | 0.890 | 0.718 |
| `search-nudged` | 0.904 | 0.756 |
| `ceiling` | 0.945 | 0.967 |

<!-- /generated:cycles -->

<!-- generated:chart:families -->

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="results/charts/families-dark.svg">
  <img alt="Each arm's score in each question family" src="results/charts/families-light.svg">
</picture>

<!-- /generated:chart:families -->

<!-- generated:families -->

| Family | `floor` | `summary` | `summary-big` | `search` | `search-nudged` | `ceiling` |
| --- | --- | --- | --- | --- | --- | --- |
| buried_constraint | 0.000 | 0.671 | 0.773 | 0.709 | 0.722 | 0.954 |
| decision_override | 0.000 | 0.584 | 0.767 | 0.860 | 0.871 | 0.982 |
| entity_confusion | 0.000 | 0.690 | 0.805 | 0.790 | 0.814 | 0.993 |
| reference_resolution | 0.000 | 0.242 | 0.562 | 0.702 | 0.809 | 0.888 |
| numeric_precision | 0.000 | 0.574 | 0.716 | 0.840 | 0.840 | 1.000 |
| conditional_scope | 0.000 | 0.597 | 0.778 | 0.853 | 0.877 | 0.851 |
| task_continuity | 0.000 | 0.068 | 0.603 | 0.828 | 0.838 | 0.973 |
| provenance_authority | 0.000 | 0.782 | 0.790 | 0.841 | 0.860 | 0.994 |

<!-- /generated:families -->

### How noisy summary state is

<!-- generated:chart:flip -->

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="results/charts/flip-dark.svg">
  <img alt="Flip rate between the two summary runs, by family" src="results/charts/flip-light.svg">
</picture>

<!-- /generated:chart:flip -->

<!-- generated:flip -->

| Family | Flip rate |
| --- | --- |
| buried_constraint | 5.4% (11 of 202) |
| decision_override | 1.8% (5 of 279) |
| entity_confusion | 1.1% (3 of 274) |
| reference_resolution | 2.2% (4 of 178) |
| numeric_precision | 0.6% (1 of 162) |
| conditional_scope | 5.4% (14 of 260) |
| task_continuity | 0.0% (0 of 183) |
| provenance_authority | 3.2% (5 of 156) |
| **all families** | 2.5% (43 of 1694) |

<!-- /generated:flip -->

## Cost

<!-- generated:cost -->

| Arm | Questions | Correct | Tokens / question | Dollars | $ / 1,000 correct |
| --- | --- | --- | --- | --- | --- |
| `floor` | 1,802 | 108 | 597 | $0.16 | $1.46 |
| `summary` | 1,802 | 969 | 2,381 | $0.55 | $0.57 |
| `summary-big` | 1,802 | 1,309 | 6,980 | $1.42 | $1.08 |
| `search` | 1,802 | 1,416 | 5,588 | $1.29 | $0.91 |
| `search-nudged` | 1,802 | 1,464 | 9,344 | $2.05 | $1.40 |
| `ceiling` | 1,802 | 1,715 | 75,846 | $7.76 | $4.53 |

Reader requests only; $13.23 for the main run.
Per 1,000 correct answers `search` cost $0.91 and `summary-big` $1.08: `search` was cheaper.

<!-- /generated:cost -->

Everything the project paid for, from the spend ledger:

<!-- generated:spend -->

| Part | Paid calls | Dollars |
| --- | --- | --- |
| Memories (compactor calls) | 480 | $2.94 |
| Main run (pilot included) | 15,992 | $14.14 |
| Second `summary` run | 1,802 | $0.55 |
| Second model | 2,600 | $21.41 |
| Calibration and checks | 521 | $3.09 |
| **Total** | 21,395 | **$42.13** |

The ledger counts every paid call; the cost table counts only the requests saved in each run's traces.

<!-- /generated:spend -->

## Second model

<!-- generated:chart:second-model -->

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="results/charts/second-model-dark.svg">
  <img alt="Score and search rate for both models on their shared questions" src="results/charts/second-model-light.svg">
</picture>

<!-- /generated:chart:second-model -->

<!-- generated:second-model -->

`claude-sonnet-5-5` at effort `high`, 48 cases.

| Arm | Questions | Score | 95% interval | Usable | Stale-answer rate | Trap rate | Tokens / question | $ / question | $ / correct |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `summary` | 384 | 0.425 | [0.383, 0.469] | 100.0% | 10.0% of 209 | 0.0% of 170 | 2,262 | $0.0050 | $0.0119 |
| `summary-big` | 384 | 0.617 | [0.568, 0.667] | 100.0% | 17.2% of 209 | 0.0% of 170 | 7,172 | $0.0152 | $0.0247 |
| `search` | 384 | 0.812 | [0.776, 0.847] | 100.0% | 16.7% of 209 | 0.6% of 170 | 6,988 | $0.0158 | $0.0201 |
| `search-nudged` | 384 | 0.797 | [0.759, 0.838] | 100.0% | 16.3% of 209 | 2.4% of 170 | 8,711 | $0.0197 | $0.0254 |

On the questions both models answered:

| Arm | Questions | Score, `claude-haiku-5-5` | Score, `claude-sonnet-5-5` | Search rate, `claude-haiku-5-5` | Search rate, `claude-sonnet-5-5` |
| --- | --- | --- | --- | --- | --- |
| `summary` | 384 | 0.416 | 0.425 |  |  |
| `summary-big` | 384 | 0.561 | 0.617 |  |  |
| `search` | 384 | 0.721 | 0.812 | 60.4% | 71.4% |
| `search-nudged` | 384 | 0.767 | 0.797 | 100.0% | 94.5% |

<!-- /generated:second-model -->

## Gallery

<!-- generated:gallery -->

No traces picked yet (`results/gallery-picks.json`).

<!-- /generated:gallery -->

## Limitations

## Next steps
