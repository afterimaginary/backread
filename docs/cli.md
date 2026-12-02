# The backread command

`backread` searches the part of a Claude Code session that a context summary replaced: the conversation before the last compaction, including tool results and subagent transcripts ([what it searches](transcript-format.md#what-backread-searches)). It uses only the Python standard library.

```bash
backread search <words>      # up to 3 snippets, best first, each with a handle
backread get <handle>        # the record a handle names, up to 4,000 characters
```

From a checkout, run it as `uv run backread …` or `uv run python -m backread …`.

The [Claude Code plugin](plugin.md) bundles it, with a skill and a hook that points the model at it after each compaction.

## Which transcript

Both commands read the most recently written main transcript in Claude Code's project folder for the working directory: `~/.claude/projects/<project>/` (or under `$CLAUDE_CONFIG_DIR`), where `<project>` is the directory's path with every character other than an ASCII letter or digit replaced by `-` (two for an emoji or other character outside the Basic Multilingual Plane). Claude Code cuts a name longer than 200 characters to 200 and adds `-` and a hash of the full path; backread computes the same name ([details](transcript-format.md#where-the-files-live)). When that folder has no transcript, backread also looks, as Claude Code does, in folders with the same first 200 characters, and uses the transcripts that record the directory as their `cwd`. When that folder has no transcript, the nearest parent directory's folder is used, so it also works from a subdirectory of the session's.

Search output names the project folder and session it read. `--transcript PATH` names the transcript instead. A `*` in it stands for one folder, and backread expands it itself, so `--transcript '~/.claude/projects/*/<session>.jsonl'` works quoted or not; it must match exactly one file. Pass it when several sessions are running in the same directory, since the newest file may belong to another one; a hook gets the right path as `transcript_path`.

## Output

```
$ backread search brake pads
Matches from the conversation before the last compaction (project -work-scratch, session 00000000-0000-4000-8000-000000000001), best first:

[a08def6cfa45fe315:L17] result from Grep, in subagent a08def6cfa45fe315, 2026-11-27 02:02 UTC
notes/bikes.md:5:Brake pads: rear pads are at about 30 percent; order the organic compound ones.

…

`backread get <handle>` prints the whole record.
```

Each result starts with its handle in brackets and says what the record is (a user or assistant message, a call to a tool or its result, an attached file, a delivered message, or an earlier summary), which subagent it came from, and when it was written. A record the model still sees verbatim after the summary is marked `still in context after the summary`, since finding it recovers nothing.

Snippets follow the search module's caps: at most 500 characters each and 1,600 in total, cut around the matched words with `…` marking a cut.

A handle names the transcript line the text came from: `L42` in the main transcript, `<agentId>:L17` in a subagent's, with `.1`, `.2` when one line holds several blocks. When the match is deep inside a long record, search prints the chunk's handle instead, such as `L42#3`, and `get` prints the record from that chunk on. A record longer than 4,000 characters is cut where a chunk starts, and ends with a note giving the range shown and the handle that continues exactly there:

```
[Cut: characters 1 to 3,912 of 12,345. `backread get L42#5` continues.]
```

## Exit status

| Status | Meaning | Output |
| --- | --- | --- |
| 0 | Something was printed | The results, on stdout |
| 1 | Nothing was found: no match, or nothing to search yet (no compaction, or nothing searchable before it) | Why, and for no match what to try instead, on stdout |
| 2 | The command couldn't run: bad arguments, a query of only common words, an unknown handle, no transcript for the folder, or an unreadable transcript | What went wrong and how to fix it, on stderr |

## The cache

The index is built the first time a transcript is searched and cached in `$BACKREAD_CACHE_DIR`, else `$XDG_CACHE_HOME/backread`, else `~/.cache/backread`, one file per transcript. It is keyed by a hash of the transcript through its last compaction boundary and of backread's own code, so later turns don't invalidate it and the next compaction does. Nothing runs in the background. A cache that can't be read is rebuilt, and one that can't be written is skipped. The cache is a pickle, which can run code when loaded, so it is used only in a folder that belongs to the user and that no one else can write to; backread creates its folder that way. An index can be a few times the size of its transcript, so after each write the folder keeps only the 8 most recently used files, and drops older ones once together they pass 512 MB; the file just written is always kept, and a cache hit counts as a use. Only backread's own files are counted or removed, plus partial writes more than an hour old.
