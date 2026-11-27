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

| Command         | Does                                                                                   |
| --------------- | -------------------------------------------------------------------------------------- |
| `make ready`    | Lint, format check, type check and unit tests. Run it before opening a pull request.   |
| `make verify`   | `ready` plus slower offline tests. CI runs it on every PR.                             |
| `make test`     | The whole offline test suite, against the fake model. Needs no API key.                |
| `make estimate` | Expected tokens and dollars for the real run. A stub for now.                          |
| `make report`   | Regenerates the report's numbers, tables and charts from saved traces. A stub for now. |

None of these makes a paid API call. Commands that call a model print a cost estimate first and stop at a hard spend cap.

## Pull requests

- Keep each pull request to one change, and link the issue it resolves.
- Add or update tests for any change in behaviour.
- Use [Conventional Commits](https://www.conventionalcommits.org/) for the pull request title, e.g. `fix(search): cap snippet length`.
- Fill in the pull request template, including what you ran to verify the change.
