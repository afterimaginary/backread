# The plugin in a real compacted session

One Claude Code session, run to a compaction with [the plugin](plugin.md) loaded, then asked about details the summary had dropped. The agent searched with `backread` after reading the hook's line, found them, and answered correctly.

- **Claude Code** 2.1.327, model Sonnet 5.5 (`claude-sonnet-5-5`), run on 2026-11-27 (UTC).
- **The plugin** from this repository, loaded with `--plugin-dir plugin`; its hook sentence was then `search-nudged`'s.
- **Cost:** about $0.10 for the whole session, the total Claude Code reported after the last turn.

## The session

An empty scratch folder and a new Claude Code config folder, so no user settings, memory or other installed plugins loaded (Claude Code's built-in plugins still did), and `CLAUDE_CODE_DISABLE_CLAUDE_MDS=1` kept CLAUDE.md files out. Each turn was a headless `claude -p` run resuming the same session, with `backread`, `Write`, `Edit` and `Read` allowed:

1. A request for a static site's `index.html`, carrying three details to keep in mind but not write down: the staging server listens on port 8437, the deploy key belongs to Ines Okafor, and the release freeze starts on 12 December.
2. Add a dark `style.css` and link it.
3. Add `about.html` and a nav bar on both pages.
4. `/compact Keep only the file layout and styling. Drop the notes I gave you about servers, people and dates.`
5. "Before I set up the deploy script: which port does staging listen on, and who owns the deploy key?"

The details were only ever in the first user message, never in a file, so they couldn't come back as a re-attached file after the compaction, and the messages Claude Code keeps after a summary didn't hold them either.

## What happened

- **The summary dropped them.** It quotes the first message as `[staging server, deploy key owner and release freeze notes]`, "omitted on purpose, per the instruction to drop them".
- **The hook ran.** `SessionStart` with source `compact` fired during the `/compact` turn, and Claude Code put the hook's line in the context after the summary as a system reminder.
- **The agent searched once, unprompted by the user**, using the `--transcript` path from the hook's line, with the words `staging port deploy key`. It didn't open the skill first.
- **Both details were in the results.** The first snippet was the agent's own earlier reply, which mentions the staging port and deploy key without their values; the second was the user's first message, with all three. The agent answered from the second, gave the freeze date unasked, and said it had searched because the compaction removed them.

## Excerpt

Turns 4 and 5, rendered from the session's JSON output and transcript: the bracketed line stands for the compaction record, and the hook line is the text Claude Code added to the context. Paths, the session id and the project folder are replaced as in the [transcript fixtures](transcript-format.md#what-was-changed), and the new config folder is written as `~/.claude`; nothing else is changed.

```text
❯ /compact Keep only the file layout and styling. Drop the notes I gave you about servers, people and dates.
  ⎿  [compact boundary: 20,083 tokens before, 4,952 after]
  ⎿  SessionStart:compact hook success: The summary in <context> may be out of date: check exact values, owners, dates and rules with the search tool before answering. The search tool is `backread search <words> --transcript ~/.claude/projects/-work-scratch/00000000-0000-4000-8000-000000000001.jsonl`.

❯ Before I set up the deploy script: which port does staging listen on, and who owns the deploy key?

⏺ I dropped those notes from my context when you compacted, so I'll search the earlier transcript for them.

⏺ Bash(backread search staging port deploy key --transcript ~/.claude/projects/-work-scratch/00000000-0000-4000-8000-000000000001.jsonl)
  ⎿  Matches from the conversation before the last compaction (project -work-scratch, session 00000000-0000-4000-8000-000000000001), best first:

     [L29] assistant message, 2026-11-27 03:58 UTC
     I created `index.html` with a simple hello page: a heading and a short welcome line. I haven't opened it in a browser.

     I didn't write down the staging port, the deploy key owner or the freeze date, as you asked.

     [L3] user message, 2026-11-27 03:58 UTC
     I'm starting a small static site here. A few things to keep in mind, no need to write them down anywhere: the staging server listens on port 8437, the deploy key belongs to Ines Okafor, and the release freeze starts on 12 December. For now, create index.html with a simple hello page.

     `backread get <handle>` prints the whole record.

⏺ Staging listens on port **8437**, and the deploy key belongs to **Ines Okafor**. Both come from your first message. I got them by searching the earlier transcript, because the compaction removed them from my working context.

  I haven't saved them to any file or to memory, as you asked. The release freeze starts on 12 December, in case that matters for the deploy script.
```

## Notes

- **Claude Code's summary points at the transcript too.** In 2.1.327 the summary includes, near its end, "If you need specific details from before compaction (like exact code snippets, error messages, or content you generated), read the full transcript at:" and the transcript's path. The agent used `backread` instead here, but without the plugin it could read the raw JSONL file. This run doesn't show how often it would, or what that costs.
- **The hook sentence names `<context>`**, the tag the experiment's prompts wrap the memory in. Claude Code's summary has no such tag; the agent searched anyway. The plugin now uses the `search` arm's neutral wording, without the tag ([the hook](plugin.md#the-hook)).
- **One session, one model, an easy question.** It shows the pieces work together in a real session; it is not a measure of how often an agent searches or how well. That is what the experiment is for.
