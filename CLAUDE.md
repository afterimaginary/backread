# backread

An experiment and a small tool: when a long agent session is compacted into a summary, can the agent recover what the summary dropped by searching the original conversation, does it know when to look, and is that cheaper than a bigger summary? What's being built: [docs/brief.md](docs/brief.md). Progress: [docs/process/STATE.md](docs/process/STATE.md).

## Verification

- Before asking for a review: `make ready`
- The full suite, `make verify`, runs as the PR's required `verify` check. Do not run it locally unless you are changing it or reproducing a failure.

## Project notes

- **Toolchain:** Python 3.13 via `uv` (`uv sync` once). `ruff`, `pyright` (strict) and `pytest`. Run tools through `uv run`.
- **Git hooks:** a new clone runs `make hooks` once so `make ready` runs before every push.
- **Paid API calls are explicit.** `ready`, `verify` and every test run offline against the fake model. Any command that calls the Anthropic API prints its estimate first and stops at the hard spend cap. Build the client with a bare `anthropic.Anthropic()` so it resolves credentials itself (`ANTHROPIC_API_KEY` or an `ant auth login` profile); never require the key variable directly.
- **Never commit** an API key, real Claude Code session transcripts other than the captured fixtures, or downloaded dataset files.
- **No judge model.** All scoring is mechanical.
- **Hypotheses in `PLAN.md` are frozen** once committed. Surprises go in the report.
- **Public repo.** Commits use the `afterimaginary` handle and the GitHub noreply email. No personal paths, hostnames or names in anything tracked.
