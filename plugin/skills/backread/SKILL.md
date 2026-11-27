---
name: backread
description: Search the part of this session that a context summary replaced, with the backread command. Use after a compaction, before relying on the summary for an exact value, name, owner, date, path, error message or rule from earlier in the session, or when the summary seems vague, contradictory or out of date.
---

# Searching what the summary replaced

After a compaction, the summary is all you see of the conversation before it. Summaries drop and blur details. `backread` searches the original conversation before the last compaction: messages, tool calls and results, attached files and subagent transcripts.

## When to search

- You need an exact detail from before the summary: a number, setting, name, owner, date, path, command, error text or decision.
- The summary is vague about it ("a port was configured"), or two things in it disagree.
- A detail may have changed during the session and the summary may only have kept one version.

Don't search for what the summary or the visible conversation already states plainly, or for anything after the compaction.

## The two commands

```bash
backread search <words>      # up to 3 snippets, best first, each with a handle in brackets
backread get <handle>        # the whole record a handle names, up to 4,000 characters
```

- Search for words that would appear as written: names, numbers, file names, error text. Common words alone are refused.
- Snippets are cut around the matched words, at most 500 characters each and 1,600 in total. When one looks relevant but is cut, `get` its handle. A record longer than 4,000 characters ends with the handle that continues it.
- A result marked `still in context after the summary` is something you already have.
- Exit status 1 means nothing was found: try different words once or twice, then answer from what you have and say what you couldn't confirm. Exit status 2 means the command couldn't run; the message says why.

## Which session

By default `backread` reads the newest transcript for the working directory, which may be another session's when several run in the same folder. The line added after each compaction gives this session's `--transcript` path: pass it to both commands.
