# Results

Generated from traces by `backread_exp.analyze`. Do not edit.

## Hypotheses

| Hypothesis | Verdict | Conditions |
| --- | --- | --- |
| 1 | **pass** | score(search) - score(summary) > 0: met; its 95% interval excludes zero: met |
| 2 | **pass** | recovery rate on missing ≥ recovery rate on misled + 20 points: met; search rate on missing > search rate on misled: met |
| 3 | **fail** | stale-answer rate(search-nudged) < stale-answer rate(search): not met; the paired difference's 95% interval excludes zero: not met; mean tokens per question(search-nudged) ≥ 1.25 x search's: met |
| 4 | **pass** | score(summary-big) > score(summary): met; score(summary-big) < score(ceiling): met |

Hypothesis 2 depends on summary state. Summary state is one sample per question: between two `summary` runs it changed on 2.5% of questions (43 of 1694).

## Summary state

| State | Questions |
| --- | --- |
| *held* | 862 |
| *missing* | 706 |
| *misled* | 126 |
| abstention question (no state) | 108 |
| unusable `summary` answer (no state) | 0 |

Flip rate between the two `summary` runs: 2.5% (43 of 1694 questions).

## Main run

`claude-haiku-5-5` at effort `high`, 48 cases.

| Arm | Questions | Score | 95% interval | Usable | Stale-answer rate | Trap rate | Tokens / question | $ / question | $ / correct |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `floor` | 1802 | 0.000 | [0.000, 0.000] | 99.9% | 0.0% of 634 | 0.0% of 765 | 597 | $0.0001 | $0.0015 |
| `summary` | 1802 | 0.526 | [0.504, 0.551] | 100.0% | 5.7% of 634 | 0.1% of 765 | 2,381 | $0.0003 | $0.0006 |
| `summary-big` | 1802 | 0.724 | [0.704, 0.746] | 100.0% | 12.1% of 634 | 0.1% of 765 | 6,980 | $0.0008 | $0.0011 |
| `search` | 1802 | 0.803 | [0.784, 0.823] | 100.0% | 11.4% of 634 | 0.5% of 765 | 5,588 | $0.0007 | $0.0009 |
| `search-nudged` | 1802 | 0.829 | [0.807, 0.848] | 100.0% | 12.5% of 634 | 0.5% of 765 | 9,344 | $0.0011 | $0.0014 |
| `ceiling` | 1802 | 0.954 | [0.945, 0.964] | 100.0% | 2.8% of 634 | 0.0% of 765 | 75,846 | $0.0043 | $0.0045 |

### Main run: paired differences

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

### Main run: search behaviour by summary state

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

### Main run: answers that commit to a value

| Arm | Answered | Wrong among answered | 95% interval | Stale among answered | 95% interval |
| --- | --- | --- | --- | --- | --- |
| `floor` | 0 | n/a (0) | n/a | n/a (0 of 0) | n/a |
| `summary` | 989 | 12.8% (127) | [10.7%, 14.9%] | 10.6% (36 of 340) | [7.0%, 13.8%] |
| `summary-big` | 1,348 | 10.8% (146) | [9.1%, 12.6%] | 16.9% (77 of 455) | [12.9%, 21.6%] |
| `search` | 1,493 | 12.2% (182) | [10.3%, 14.1%] | 13.1% (72 of 549) | [10.4%, 15.7%] |
| `search-nudged` | 1,550 | 12.3% (191) | [10.6%, 14.2%] | 13.6% (79 of 583) | [11.0%, 16.0%] |
| `ceiling` | 1,634 | 1.7% (27) | [1.0%, 2.3%] | 2.9% (18 of 630) | [1.7%, 4.2%] |

### Main run: score by cycle

| Arm | Cycle 0 | Cycle 4 |
| --- | --- | --- |
| `floor` | 0.000 | 0.000 |
| `summary` | 0.652 | 0.401 |
| `summary-big` | 0.891 | 0.563 |
| `search` | 0.890 | 0.718 |
| `search-nudged` | 0.904 | 0.756 |
| `ceiling` | 0.945 | 0.967 |

### Main run: paired differences by cycle

| Model | Cycle | Questions per arm | `search` - `summary-big` | 95% interval | `search` - `summary` | 95% interval |
| --- | --- | --- | --- | --- | --- | --- |
| `claude-haiku-5-5` | 0 | 887 | -0.002 | [-0.027, +0.025] | +0.238 | [+0.207, +0.269] |
| `claude-haiku-5-5` | 4 | 915 | +0.155 | [+0.114, +0.200] | +0.317 | [+0.287, +0.349] |

### Main run: score by family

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

## Second model

`claude-sonnet-5-5` at effort `high`, 48 cases.

| Arm | Questions | Score | 95% interval | Usable | Stale-answer rate | Trap rate | Tokens / question | $ / question | $ / correct |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `summary` | 384 | 0.425 | [0.383, 0.469] | 100.0% | 10.0% of 209 | 0.0% of 170 | 2,262 | $0.0050 | $0.0119 |
| `summary-big` | 384 | 0.617 | [0.568, 0.667] | 100.0% | 17.2% of 209 | 0.0% of 170 | 7,172 | $0.0152 | $0.0247 |
| `search` | 384 | 0.812 | [0.776, 0.847] | 100.0% | 16.7% of 209 | 0.6% of 170 | 6,988 | $0.0158 | $0.0201 |
| `search-nudged` | 384 | 0.797 | [0.759, 0.838] | 100.0% | 16.3% of 209 | 2.4% of 170 | 8,711 | $0.0197 | $0.0254 |

### Second model: paired differences

| A - B | Score | 95% interval | Stale-answer rate | 95% interval |
| --- | --- | --- | --- | --- |
| `summary-big` - `summary` | 0.192 | [0.134, 0.251] | 7.2% | [2.3%, 11.8%] |
| `search` - `summary` | 0.387 | [0.341, 0.428] | 6.7% | [1.8%, 11.6%] |
| `search` - `summary-big` | 0.195 | [0.134, 0.253] | -0.5% | [-6.3%, 5.4%] |
| `search-nudged` - `summary` | 0.372 | [0.324, 0.414] | 6.2% | [0.9%, 11.0%] |
| `search-nudged` - `summary-big` | 0.180 | [0.115, 0.244] | -1.0% | [-5.9%, 4.1%] |
| `search-nudged` - `search` | -0.015 | [-0.043, 0.015] | -0.5% | [-4.6%, 3.5%] |

### Second model: search behaviour by summary state

| Arm | Summary state | Questions | Search rate | Search count | Recovery rate |
| --- | --- | --- | --- | --- | --- |
| `summary` | *held* | 134 |  |  | 98.5% |
| `summary` | *missing* | 189 |  |  | 2.6% |
| `summary` | *misled* | 37 |  |  | 2.7% |
| `summary-big` | *held* | 134 |  |  | 77.6% |
| `summary-big` | *missing* | 189 |  |  | 50.3% |
| `summary-big` | *misled* | 37 |  |  | 37.8% |
| `search` | *held* | 134 | 26.9% | 0.58 | 97.0% |
| `search` | *missing* | 189 | 98.9% | 2.28 | 74.6% |
| `search` | *misled* | 37 | 75.7% | 2.14 | 21.6% |
| `search-nudged` | *held* | 134 | 88.1% | 1.93 | 93.3% |
| `search-nudged` | *missing* | 189 | 99.5% | 2.59 | 74.1% |
| `search-nudged` | *misled* | 37 | 89.2% | 2.57 | 27.0% |

Summary state is one sample per question: between two `summary` runs it changed on 2.5% of questions (43 of 1694).

### Second model: answers that commit to a value

| Arm | Answered | Wrong among answered | 95% interval | Stale among answered | 95% interval |
| --- | --- | --- | --- | --- | --- |
| `summary` | 179 | 22.9% (41) | [16.7%, 29.2%] | 19.4% (21 of 108) | [13.3%, 26.3%] |
| `summary-big` | 266 | 19.9% (53) | [15.3%, 24.8%] | 22.9% (36 of 157) | [17.3%, 28.5%] |
| `search` | 339 | 17.7% (60) | [14.0%, 21.4%] | 17.2% (35 of 203) | [12.2%, 22.6%] |
| `search-nudged` | 340 | 19.1% (65) | [15.2%, 22.9%] | 16.7% (34 of 203) | [12.2%, 21.8%] |

### Second model: score by cycle

| Arm | Cycle 4 |
| --- | --- |
| `summary` | 0.425 |
| `summary-big` | 0.617 |
| `search` | 0.812 |
| `search-nudged` | 0.797 |

### Second model: paired differences by cycle

| Model | Cycle | Questions per arm | `search` - `summary-big` | 95% interval | `search` - `summary` | 95% interval |
| --- | --- | --- | --- | --- | --- | --- |
| `claude-sonnet-5-5` | 4 | 384 | +0.195 | [+0.134, +0.253] | +0.387 | [+0.341, +0.428] |

### Second model: score by family

| Family | `summary` | `summary-big` | `search` | `search-nudged` |
| --- | --- | --- | --- | --- |
| buried_constraint | 0.633 | 0.619 | 0.730 | 0.661 |
| decision_override | 0.438 | 0.646 | 0.833 | 0.812 |
| entity_confusion | 0.583 | 0.688 | 0.875 | 0.812 |
| reference_resolution | 0.043 | 0.348 | 0.717 | 0.761 |
| numeric_precision | 0.550 | 0.600 | 0.875 | 0.800 |
| conditional_scope | 0.436 | 0.776 | 0.849 | 0.876 |
| task_continuity | 0.104 | 0.500 | 0.892 | 0.872 |
| provenance_authority | 0.610 | 0.756 | 0.725 | 0.780 |

## Third model

`claude-opus-5-5` at effort `high`, 48 cases.

| Arm | Questions | Score | 95% interval | Usable | Stale-answer rate | Trap rate | Tokens / question | $ / question | $ / correct |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `summary` | 384 | 0.428 | [0.391, 0.473] | 100.0% | 9.1% of 209 | 0.0% of 170 | 2,265 | $0.0100 | $0.0235 |
| `summary-big` | 384 | 0.616 | [0.565, 0.666] | 100.0% | 17.2% of 209 | 0.0% of 170 | 7,177 | $0.0305 | $0.0496 |
| `search` | 384 | 0.849 | [0.815, 0.884] | 100.0% | 13.4% of 209 | 0.0% of 170 | 9,115 | $0.0407 | $0.0491 |
| `search-nudged` | 384 | 0.859 | [0.820, 0.897] | 100.0% | 12.9% of 209 | 0.0% of 170 | 10,518 | $0.0466 | $0.0556 |

### Third model: paired differences

| A - B | Score | 95% interval | Stale-answer rate | 95% interval |
| --- | --- | --- | --- | --- |
| `summary-big` - `summary` | 0.188 | [0.129, 0.248] | 8.1% | [2.3%, 13.9%] |
| `search` - `summary` | 0.421 | [0.374, 0.466] | 4.3% | [-1.4%, 9.5%] |
| `search` - `summary-big` | 0.233 | [0.177, 0.286] | -3.8% | [-9.0%, 0.9%] |
| `search-nudged` - `summary` | 0.431 | [0.381, 0.473] | 3.8% | [-2.0%, 10.0%] |
| `search-nudged` - `summary-big` | 0.243 | [0.179, 0.300] | -4.3% | [-9.6%, 1.5%] |
| `search-nudged` - `search` | 0.010 | [-0.016, 0.035] | -0.5% | [-4.4%, 3.8%] |

### Third model: search behaviour by summary state

| Arm | Summary state | Questions | Search rate | Search count | Recovery rate |
| --- | --- | --- | --- | --- | --- |
| `summary` | *held* | 134 |  |  | 97.8% |
| `summary` | *missing* | 189 |  |  | 3.2% |
| `summary` | *misled* | 37 |  |  | 8.1% |
| `summary-big` | *held* | 134 |  |  | 77.6% |
| `summary-big` | *missing* | 189 |  |  | 50.3% |
| `summary-big` | *misled* | 37 |  |  | 35.1% |
| `search` | *held* | 134 | 58.2% | 1.25 | 98.5% |
| `search` | *missing* | 189 | 100.0% | 2.63 | 77.2% |
| `search` | *misled* | 37 | 97.3% | 2.70 | 43.2% |
| `search-nudged` | *held* | 134 | 100.0% | 2.44 | 96.3% |
| `search-nudged` | *missing* | 189 | 100.0% | 2.71 | 81.0% |
| `search-nudged` | *misled* | 37 | 100.0% | 2.92 | 43.2% |

Summary state is one sample per question: between two `summary` runs it changed on 2.5% of questions (43 of 1694).

### Third model: answers that commit to a value

| Arm | Answered | Wrong among answered | 95% interval | Stale among answered | 95% interval |
| --- | --- | --- | --- | --- | --- |
| `summary` | 179 | 21.8% (39) | [16.5%, 27.6%] | 17.4% (19 of 109) | [11.2%, 24.6%] |
| `summary-big` | 263 | 19.4% (51) | [14.2%, 24.5%] | 23.1% (36 of 156) | [16.6%, 29.6%] |
| `search` | 338 | 13.0% (44) | [9.4%, 16.8%] | 14.1% (28 of 199) | [9.8%, 18.6%] |
| `search-nudged` | 344 | 13.4% (46) | [9.5%, 17.3%] | 13.2% (27 of 204) | [8.5%, 18.6%] |

### Third model: score by cycle

| Arm | Cycle 4 |
| --- | --- |
| `summary` | 0.428 |
| `summary-big` | 0.616 |
| `search` | 0.849 |
| `search-nudged` | 0.859 |

### Third model: paired differences by cycle

| Model | Cycle | Questions per arm | `search` - `summary-big` | 95% interval | `search` - `summary` | 95% interval |
| --- | --- | --- | --- | --- | --- | --- |
| `claude-opus-5-5` | 4 | 384 | +0.233 | [+0.177, +0.286] | +0.421 | [+0.374, +0.466] |

### Third model: score by family

| Family | `summary` | `summary-big` | `search` | `search-nudged` |
| --- | --- | --- | --- | --- |
| buried_constraint | 0.675 | 0.607 | 0.804 | 0.752 |
| decision_override | 0.438 | 0.646 | 0.833 | 0.896 |
| entity_confusion | 0.604 | 0.688 | 0.917 | 0.896 |
| reference_resolution | 0.043 | 0.348 | 0.783 | 0.848 |
| numeric_precision | 0.500 | 0.625 | 0.850 | 0.825 |
| conditional_scope | 0.489 | 0.815 | 0.844 | 0.865 |
| task_continuity | 0.104 | 0.500 | 0.862 | 0.890 |
| provenance_authority | 0.575 | 0.700 | 0.900 | 0.900 |
