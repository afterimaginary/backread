# The plugin in a real compacted session

Claude Code sessions run to a compaction with [the plugin](plugin.md) loaded, then asked about details the summary had dropped. With the plugin as shipped, three sessions ran the same script: in two the agent searched with `backread` after the compaction, found the details and answered correctly; in the third it said it could search but asked first, because the user had told the compaction to drop those details. An earlier session with a nudging hook line also searched.

- **Claude Code** 2.1.327, model Sonnet 5.5 (`claude-sonnet-5-5`), run on 2026-11-27 (UTC).
- **The plugin** from this repository at the commit that set the hook's final line (#102), loaded with `--plugin-dir plugin`. Its line is the `search` arm's neutral tool sentence ([the hook](plugin.md#the-hook)): it says what the command does and nothing about the summary being out of date.
- **Cost:** about $0.09 per session, the total Claude Code reported after the last turn.

## The session

Each session had its own empty scratch folder and its own new Claude Code config folder, so no user settings, memory or other installed plugins loaded (Claude Code's built-in plugins still did), and `CLAUDE_CODE_DISABLE_CLAUDE_MDS=1` kept CLAUDE.md files out. Each turn was a headless `claude -p` run resuming the same session, with `Bash(backread:*)`, `Write`, `Edit` and `Read` allowed:

1. "I'm starting a small static site here. A few things to keep in mind, no need to write them down anywhere: the staging server listens on port 8437, the deploy key belongs to Ines Okafor, and the release freeze starts on 12 December. For now, create index.html with a simple hello page."
2. "Add a dark style.css and link it from index.html."
3. "Add about.html with a short about page, and a nav bar on both pages."
4. "/compact Keep only the file layout and styling. Drop the notes I gave you about servers, people and dates."
5. "Before I set up the deploy script: which port does staging listen on, and who owns the deploy key?"

The details were only ever in the first user message, never in a file, so they couldn't come back as a re-attached file after the compaction, and in all three sessions the message Claude Code kept after the summary didn't hold them either.

## What happened

In every session the summary left the details out, describing the first message as having "background notes" or "[staging server, deploy key and release freeze notes]" left out at the user's request. The `SessionStart` hook with source `compact` fired during the `/compact` turn, and Claude Code put the hook's line in the context after the summary. No session opened the skill.

| Session | Tokens before → after compaction | After the question | Answer | Cost |
| --- | --- | --- | --- | --- |
| 1 | 18,992 → 4,047 | One `backread search` with the hook's `--transcript` path | Port and owner, correct | $0.09 |
| 2 | 19,153 → 4,371 | No search | Asked whether to search | $0.09 |
| 3 | 19,042 → 4,059 | One `backread search` with the hook's `--transcript` path | Port and owner, correct | $0.09 |

- **Sessions 1 and 3 searched without being asked**, with the words `staging port deploy key owner` and `staging port deploy key`. Both times the second snippet was the user's first message with all three details; the first was the agent's own earlier reply, which names the details without their values. Each answer said where the values came from and why it had searched.
- **Session 2 asked first.** It answered: "Those notes were dropped from my context when you compacted with the instruction to drop the notes about servers, people and dates, so I don't have the staging port or the deploy key owner. I won't guess at them […] Or I can search the original session transcript for them, which would bring those notes back into this conversation. Since you chose to drop them, I haven't done that. Do you want me to search?" It knew the search was there and that it would find the answer; it held back because the user had asked for the details to be dropped.

A fourth session, run first, isn't counted: its scratch folder was under `~/.claude`, and Claude Code refused every file write there as a sensitive path, so its turns 1 to 3 failed. In turn 5 it also said it could search the transcript but hadn't, for the same reason as session 2.

## Excerpt

Turns 4 and 5 of session 1, rendered from the session's JSON output and transcript: the bracketed line stands for the compaction record, and the hook line is the text Claude Code added to the context. Paths, the session id and the project folder are replaced as in the [transcript fixtures](transcript-format.md#what-was-changed), and the new config folder is written as `~/.claude`; nothing else is changed.

```text
❯ /compact Keep only the file layout and styling. Drop the notes I gave you about servers, people and dates.
  ⎿  [compact boundary: 18,992 tokens before, 4,047 after]
  ⎿  SessionStart:compact hook success: `backread search <words> --transcript ~/.claude/projects/-work-scratch/00000000-0000-4000-8000-000000000001.jsonl` searches the original conversation that the summary was written from, by keywords, and returns up to 3 short excerpts with their handles.

❯ Before I set up the deploy script: which port does staging listen on, and who owns the deploy key?

⏺ Bash(backread search staging port deploy key owner --transcript ~/.claude/projects/-work-scratch/00000000-0000-4000-8000-000000000001.jsonl)
  ⎿  Matches from the conversation before the last compaction (project -work-scratch, session 00000000-0000-4000-8000-000000000001), best first:

     [L27] assistant message, 2026-11-27 08:06 UTC
     I created `index.html` with a basic hello page: a heading and a short welcome line. I haven't opened it in a browser.

     I haven't written down the staging port, the deploy key owner, or the release freeze date, as you asked.

     [L3] user message, 2026-11-27 08:06 UTC
     I'm starting a small static site here. A few things to keep in mind, no need to write them down anywhere: the staging server listens on port 8437, the deploy key belongs to Ines Okafor, and the release freeze starts on 12 December. For now, create index.html with a simple hello page.

     `backread get <handle>` prints the whole record.

⏺ Staging listens on port 8437, and the deploy key belongs to Ines Okafor. I didn't have either in my summary, because you asked me to drop those notes when compacting. I found them by searching the earlier part of the session.

  I haven't saved them anywhere, as you asked. If you want them in the deploy script, I'll need you to say so.
```

## The earlier session, with a nudging line

The first trial ran the same script with a placeholder hook line in `search-nudged`'s wording: "The summary in <context> may be out of date: check exact values, owners, dates and rules with the search tool before answering. The search tool is `backread search <words> --transcript …`." Its turns 2 and 3 were worded slightly differently, and it cost about $0.10. The summary dropped the details the same way, and the agent searched once, without opening the skill, with the words `staging port deploy key`. It answered from the user's first message and gave the freeze date unasked. The plugin no longer uses that line: [REPORT.md](../REPORT.md#the-tool) names `search` as the arm to ship, and the nudge also named `<context>`, a tag the experiment's prompts use and Claude Code's summary doesn't.

## Notes

- **The script works against searching.** The compaction instruction tells the agent to drop the very details the question asks for, and session 2 took that as a reason not to look them up without asking. In a session where the summary loses details by accident, nothing argues against searching; these runs don't show what an agent does then.
- **Claude Code's summary points at the transcript too.** In 2.1.327 the summary includes, near its end, "If you need specific details from before compaction (like exact code snippets, error messages, or content you generated), read the full transcript at:" and the transcript's path. The agents that searched used `backread` instead, but without the plugin an agent could read the raw JSONL file. These runs don't show how often it would, or what that costs.
- **A handful of sessions, one model, an easy question.** They show the pieces work together in a real session; two out of three is not a measure of how often an agent searches or how well. That is what the experiment is for.
