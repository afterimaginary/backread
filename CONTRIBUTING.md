# Contributing

Thanks for your interest in improving backread.

## Before you start

- **Bugs:** open an issue with what you ran, what you expected and what happened, including `claude --version` if it involves the Claude Code tool.
- **Features and larger changes:** open an issue first so the approach can be agreed before you write code.

## Development setup

Requires [uv](https://docs.astral.sh/uv/).

```bash
uv sync
make hooks   # runs `make ready` before every push
```

The experiment's dataset is generated locally by CompactBench, which needs tiktoken's `cl100k_base` tokenizer file. The first `make verify` or `make test` downloads it once (about 1.7 MB, cached under `TIKTOKEN_CACHE_DIR` or the system temp directory); after that everything runs offline. `make ready` never needs the network.

| Command         | Does                                                                                   |
| --------------- | -------------------------------------------------------------------------------------- |
| `make ready`    | Lint, format check, type check, unit tests, and the check that `PLAN.md` hasn't changed since it was frozen. Run it before opening a pull request. |
| `make verify`   | `ready` plus slower integration tests, then `scripts/check_report.py`, which fails if `make report` changes a committed generated file or if README.md's numbers differ from `results/summary.json` and the spend ledger. CI runs it on every PR. |
| `make test`     | The whole offline test suite, against the fake model. Needs no API key.                |
| `make estimate` | Expected tokens and dollars for the real run, per arm, plus the memories still to make. |
| `make report`   | Regenerates the tables (`results/summary.json`, `results/tables.md`), charts (`results/charts/`), gallery and the generated blocks in `REPORT.md` from the runs in `results/runs/`. |
| `make offline`  | The whole pipeline on 2 cases with fake models (memories, runs, tables, charts) under the ignored `data/cache/offline/`. `make report REPORT_RUNS=data/cache/offline/runs REPORT_OUT=data/cache/offline` regenerates its report. |

The generated files are committed. After a run adds traces to `results/runs/` (or a change to the analysis, charts or gallery), run `make report` and commit what it rewrites, or `verify` fails. In `REPORT.md`, everything between a `<!-- generated:NAME -->` and `<!-- /generated:NAME -->` pair is rewritten on every report; write prose outside the markers, and cite a number by pointing at its block rather than copying it. The block names are listed in `backread_exp.document`.

None of these makes a paid API call. Commands that call a model print a cost estimate first and stop at a hard spend cap.

## The frozen plan

[`PLAN.md`](PLAN.md) fixes the hypotheses, prompts, seeds and gates before any paid run, and is tagged `plan-frozen`. After the tag, the only allowed change is a new entry in its Deviations section; `make ready` fails on any other edit, and also when the tag is missing or no longer points at the commit it was made on (a `--no-tags` clone needs `git fetch origin tag plan-frozen`). Record a necessary change there, with its date and reason. On GitHub, the tag ruleset in [`.github/rulesets/plan-frozen.json`](.github/rulesets/plan-frozen.json) blocks deleting or moving the tag; a maintainer applies it with `gh api repos/{owner}/{repo}/rulesets --method POST --input .github/rulesets/plan-frozen.json`.

## Pull requests

- Keep each pull request to one change, and link the issue it resolves.
- Add or update tests for any change in behaviour.
- Use [Conventional Commits](https://www.conventionalcommits.org/) for the pull request title, e.g. `fix(search): cap snippet length`.
- Fill in the pull request template, including what you ran to verify the change.
