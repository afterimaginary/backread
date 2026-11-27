# backread plugin

After Claude Code compacts a session, the summary is all the model sees of the conversation before it. This plugin lets it search that conversation instead of guessing from the summary.

- **The `backread` command** on the Bash tool's path: `backread search <words>` prints up to 3 snippets with handles, and `backread get <handle>` prints a whole record. See [the command](../docs/cli.md).
- **A skill** saying when to search, the two commands and their limits.
- **A hook** that runs after each compaction and adds one line: the summary may be out of date, and the search command for this session's transcript.

It needs Python 3.13 or later on the path, or [uv](https://docs.astral.sh/uv/) to fetch it. More in [docs/plugin.md](../docs/plugin.md).
