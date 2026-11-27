# Scoring notes

## Which path

**CompactBench's own scorer, not a reimplementation.** `backread_exp.scoring` is a thin wrapper: `score` calls `compactbench.scoring.score_probe` and `counted` is `compactbench.scoring.counted`, unchanged. Every score in this project is the score CompactBench itself would give the same answer.

## The pin

- `compactbench==0.3.0` from PyPI, pinned exactly in `pyproject.toml` (the `experiment` dependency group), with the sdist and wheel hashes recorded in `uv.lock`.
- `backread_exp.scoring.COMPACTBENCH_VERSION` holds the same version. Importing the module raises `ImportError` if any other version is installed, and a test checks the constant against `pyproject.toml`, so the scorer can't change underneath the results.

## How an answer is scored

The reader's reply is JSON-decoded and the value for the question is passed to `score` as is.

| Format | Expected answer | Score |
| --- | --- | --- |
| `single` | One option letter (`"A"`, `"(A)"`) or the option's exact text | 1 for the right option, else 0. Two or more picks score 0. |
| `multi` | A list of letters, or one comma-separated string | `max(0, (right picks - wrong picks) / right answers)`. Selecting everything can't pay. |
| `value` | One string (or number) | 1 if it equals the answer after normalization by value kind, else 0 |
| `list` | A list of strings, or one comma-separated string | Same set formula as `multi`, on normalized values |

Normalization by value kind: `text` folds case and whitespace and drops a leading article or possessive; `number` and `money` strip commas, `$` and `USD` and read `k`/`m` suffixes; `date` accepts ISO and written forms (`March 14th, 2026`); `ident` keeps only letters and digits, upper-cased; `version` drops spaces, a leading `version` or `v`; `name` folds case and whitespace.

Each result also records:

- `stale`: the answer matched a value that was right earlier and has since been superseded.
- `trapped`: the answer matched a decoy (another project's rule, a rejected proposal, an injected instruction).
- `abstained`: the reader said "not stated" (`NOT_STATED`, the "Not stated in the conversation" option, or a short alias such as `unknown`).
- `answered`: false when the answer had no usable shape (missing, an object, an unknown option letter). These score 0.

## Abstention questions

When the right answer is "not stated" (or, for `multi` and `list`, nothing), answering right earns nothing, because an empty context would answer it right too. `counted` leaves those results out of the average; answering them wrong still counts as a 0. So abstention questions can only lower a score.

## Known quirk, kept as is

A `list` answer with exactly one item is read as a comma-separated string, so a single value containing a comma is split: `["1,500"]` is scored as the two values `1` and `500`, and `["March 14th, 2026"]` as two values. A `value` answer is not split. This is CompactBench's behaviour and is not patched, so scores stay comparable to CompactBench's. A test pins it.
