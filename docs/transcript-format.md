# Claude Code transcript format

Claude Code's transcript format is undocumented and changes between versions. This page describes the files written by **Claude Code 2.1.327**, as captured in [`tests/fixtures/claude-code/2.1.327/`](../tests/fixtures/claude-code/2.1.327/). Everything here was observed in those files or, where marked, in the companion run described below, not taken from any specification; treat other versions as unknown until they are captured too.

## The captured session

A throwaway session in an empty scratch folder holding three short notes (a garden log, sourdough notes, bike maintenance), run non-interactively with `claude -p --safe-mode --model haiku`:

1. Read two notes, run `wc -l notes/*.md`, call the `Agent` tool once with the `Explore` subagent to find which note mentions brake pads, then summarise all three notes.
2. `/compact Keep only the bike details; drop everything about bread and the garden.`
3. Ask from memory how long the sourdough note said to bulk ferment.

So the fixture has tool results (`Read`, `Bash`, `Agent`), one subagent transcript, one manual compaction and a turn after it.

`hook-input.jsonl` comes from a companion run of the same steps, since safe mode turns hooks off. That run loaded only the scratch folder's settings, which configured each hook to append its stdin to a file, and skipped CLAUDE.md files (`CLAUDE_CODE_DISABLE_CLAUDE_MDS=1`). Its session id is `…0002`; its transcript is not included.

### What was changed

[`scripts/scrub_transcript.py`](../scripts/scrub_transcript.py) wrote the fixture from the original files and refuses to write anything still holding a home path, an email address, the local user or host name, or an account or organization id. It changed only these values; every record, key and order is as Claude Code wrote it, in the same compact JSON (no spaces after `:` or `,`):

| Original | In the fixture |
| --- | --- |
| The scratch folder's absolute path | `/work/scratch` (the project folder name follows: `-work-scratch`) |
| The home directory | `~` |
| Session ids | `00000000-0000-4000-8000-00000000000N`, in file names too |
| `accountUuid`, `organizationUuid`, `preCompactOrganizations` | `00000000-0000-0000-0000-000000000000` |
| Email addresses | `[email]` |
| Request and message ids (`req_…`, `msg_…`) | `req_fixtureNNNN`, `msg_fixtureNNNN`, the same original always mapping to the same placeholder |
| Claude Code's system prompt, tool descriptions and schemas in `api-request-shape` and `prompt_snapshot`, the skill and agent listing text, and the text blocks of `api-request-blob` records (copies of what was sent to the API; their tool calls and results are kept) | `[removed]` (or `{}` for a schema) |

To capture another version, run a session like the one above and then:

```bash
uv run python scripts/scrub_transcript.py ~/.claude/projects/<project>/<session-id>.jsonl [--hook-input FILE]
```

It writes to `tests/fixtures/claude-code/<version>/`, taking the version from the records. Read the result before committing it.

## Where the files live

```
~/.claude/projects/<project>/
  <session-id>.jsonl                          the main transcript
  <session-id>/subagents/agent-<agentId>.jsonl  one per subagent run
  <session-id>/subagents/agent-<agentId>.meta.json
```

`<project>` is the session's working directory with every character other than an ASCII letter or digit replaced by `-`: `/work/scratch` becomes `-work-scratch`. Dots are replaced too, so a path segment `/.claude` becomes `--claude` (seen in the original folder name, before scrubbing). The replacement works on UTF-16 code units, so a character outside the Basic Multilingual Plane, such as an emoji, becomes `--`. A name longer than 200 characters is cut to its first 200 and followed by `-` and a hash of the full, unreplaced path: `h = h * 31 + unit` over its UTF-16 code units, wrapped to a signed 32-bit integer, with the absolute value written in base 36 (checked on 2.1.327 with a 284-character path). When the folder with that name doesn't exist, Claude Code also looks in folders with the same first 200 characters and keeps one whose transcripts record a `cwd` with the same uncut name, which covers folders left by a version that hashed the path differently. Resuming a session (`--resume`, used for each step after the first) and compacting it both keep appending to the same file under the same session id; compaction does not start a new file.

## Records

Each file is JSON Lines: one object per line, appended in the order written, never rewritten. Every record has a `type`. There are two kinds.

**Conversation records** have a `uuid` and a `parentUuid` (the record before it, or `null`), and form a chain. They also carry `timestamp`, `sessionId`, `cwd`, `version` (the Claude Code version), `gitBranch`, `isSidechain` (`true` inside a subagent file), `userType` and `entrypoint`.

| `type` | Holds |
| --- | --- |
| `user` | A prompt (`message.content` is a string), or tool results (`message.content` is a list of `tool_result` blocks). Tool-result records have `sourceToolAssistantUUID` (the assistant record that made the call) and, in the main transcript, `toolUseResult` (the tool's structured result, for example a `Read`'s file path and text or a `Bash` command's `stdout`); the subagent's tool-result records have no `toolUseResult`. Slash-command output and the compaction summary are also `user` records; see below. |
| `assistant` | One content block of a model response: `thinking`, `text` or `tool_use`. A response with several blocks is written as several records that share `message.id`. When the blocks are tool calls, each call's tool-result record sits between them in the `parentUuid` chain. Thinking text is empty (only its `signature` is kept). `message.usage` holds the token counts. |
| `attachment` | Context Claude Code added for the model, in `attachment` (with its own `attachment.type`) and, for most, the exact text the model saw in `rendered[].content`. |
| `system` | Claude Code events. Seen here: `subtype: "compact_boundary"`. With hooks on, `subtype: "stop_hook_summary"` also appears. |

A `tool_use` block's `id` matches the `tool_use_id` of the `tool_result` block that answers it.

Attachment types seen: `environment`, `model`, `date`, `deferred_tools_delta`, `deferred_tools_record`, `agent_listing_delta`, `skill_listing`, `output_style`, `output_style_instructions`, `total_tokens_reminder`, `budget_usd`, `session_context`, `credential_org`, `remote_session_change`, `prompt_snapshot`, `thinking_drop`, `queued_command` and `file`. Two matter for search:

- `file`: a file's contents attached for the model, with `attachment.filename` and the text under `attachment.content.file.content`.
- `queued_command`: a message delivered into the conversation between turns. Here it carries the subagent's report (`attachment.prompt`, starting `<agent-message from="<agentId>">`).

**Bookkeeping records** have no `uuid` and are not part of the conversation: `session-owner`, `queue-operation`, `file-history-snapshot`, `last-prompt`, `tools-used`, `mode`, `cost-state`, `atis-latch`, and `api-request-shape`, `api-request-blob` and `api-request` (a record of what was sent to the API; `api-request-blob` repeats message content already in the conversation records). A parser can skip them, and should skip any `type` it doesn't know.

## The compaction boundary

A compaction appends, in this order:

1. A `system` record with `subtype: "compact_boundary"`, `content: "Conversation compacted"`, `parentUuid: null` and `logicalParentUuid` set to the last conversation record before the compaction. `compactMetadata` holds `trigger` (`"manual"` here), `preTokens`, `postTokens`, `cumulativeDroppedTokens`, `durationMs`, `preCompactOrganizations` and `preservedSegment` / `preservedMessages` (below).
2. A `user` record with `isCompactSummary: true` and `isVisibleInTranscriptOnly: true`, whose `parentUuid` is the boundary. Its content is the summary, starting `This session is being continued from a previous conversation that ran out of context.` and including the path of the full transcript for the model to read if it needs details.
3. For a `/compact` typed by the user, three more `user` records: a `<local-command-caveat>` (`isMeta: true`), the command (`<command-name>/compact</command-name>` with the instructions in `<command-args>`), and its output (`<local-command-stdout>Compacted …`).
4. `attachment` records re-adding context: here, `file` attachments with the full text of the two notes read before the compaction (`bread.md` and `garden.md`), then `deferred_tools_delta`, `agent_listing_delta`, `skill_listing`, `environment`, `model` and `output_style_instructions`.

`preservedMessages.uuids` names records from before the boundary that the model still sees verbatim after the summary (here, the two records of the final assistant response: its thinking and its text; `allUuids` repeats the list), and `preservedMessages.anchorUuid` is the summary record they follow. They are not written again after the boundary.

So **the conversation before the last compaction** is every record above the last `compact_boundary` line in the main file. The summary and anything after it is what the model sees now.

So dropped text can come back after a compaction in two ways besides the summary: re-added `file` attachments, and the preserved messages. In the captured session the summary dropped everything about bread, but the preserved final response still holds a bread bullet (starter name, feeding ratio, hydration), and the model answered the post-compaction question about bulk fermentation correctly because `bread.md` came back as a `file` attachment. Text recovered through either route is not evidence that searching the transcript helped.

## Subagents

An `Agent` tool call in the main transcript starts a subagent, and its full conversation goes to `<session-id>/subagents/agent-<agentId>.jsonl`:

- Its records have `isSidechain: true` and `agentId`. The first is a `user` record with `parentUuid: null` holding the prompt the subagent was given.
- `agent-<agentId>.meta.json` holds `agentType` (`"Explore"`), `description`, `toolUseId` (the `id` of the `Agent` `tool_use` block in the main transcript), `requestShape` (`"foreground"` here; an earlier trial run that launched the subagent in the background wrote `"background"`) and `model`.
- In the main transcript, the `Agent` call's `tool_result` has `toolUseResult.agentId`, `agentType`, `status`, `prompt` (the task the subagent was given), `handbackReport.text` (the subagent's full report), `totalTokens` and `toolsUsed`. The tool result's text content only says that the report was delivered as a message, and the report also arrives in a `queued_command` attachment, so the same report is in the main transcript twice.

The summary written during a compaction is also produced by a subagent (the companion run's `SubagentStop` hook input shows it, with an empty `agent_type`), but in the companion run no transcript for it appeared in `subagents/`.

## What backread searches

[`backread.transcript`](../src/backread/transcript.py) turns the conversation before the last compaction into searchable records:

| Record | Kind |
| --- | --- |
| A `user` prompt, or the `text` blocks of a `user` record | `user` |
| An `assistant` `text` block | `assistant` |
| An `assistant` `tool_use` block, as the tool name and its input as JSON | `tool_call` |
| A `tool_result` block's text, named for the tool it answers | `tool_result` |
| A `file` attachment, as its file name and contents | `file` |
| A `queued_command` attachment's `prompt`, unless it is the report of a subagent whose transcript is included (which holds the same text) | `message` |
| The summary of an earlier compaction (`isCompactSummary`) | `summary` |

It leaves out `isMeta` records (command caveats, system reminders), slash commands and their output (`<command-name>`, `<local-command-stdout>`), empty thinking blocks, tool calls with no tool name, images, every other attachment type, `system` and bookkeeping records, and any `type` it doesn't know. Lines that aren't JSON objects are skipped and counted.

Subagent transcripts are included when the subagent was started before the boundary: its `.meta.json` names a `tool_use` in the conversation before the boundary (or in another included subagent's transcript), or a tool result there names its `agentId`. A subagent still running at the compaction may keep appending to its file, so its records end at the first one stamped later than the boundary. Records the boundary lists in `preservedMessages.uuids` are marked `preserved`, since the model still sees them.

Each record's handle is the line it came from: `L42` in the main transcript, `<agentId>:L17` in a subagent's, with `.1`, `.2` and so on when one line holds several searchable blocks. The files are only appended to, so a handle keeps naming the same text as the session grows and compacts again. A transcript with no compaction gives no records and a message saying there is nothing to search yet.

Every record above the boundary is included in file order, even one on a branch the conversation later left (after a rewind); the captured session has no such branch, so how Claude Code writes one is unknown.

## Hook input

A command hook gets one JSON object on stdin. Every event carries:

| Field | Meaning |
| --- | --- |
| `session_id` | The session id, which is also the transcript's file name |
| `transcript_path` | Absolute path to the main transcript, `~/.claude/projects/<project>/<session-id>.jsonl` |
| `cwd` | The session's working directory |
| `hook_event_name` | The event |

Event-specific fields seen in `hook-input.jsonl`:

| Event | Extra fields |
| --- | --- |
| `SessionStart` | `source`: `startup`, `resume` or `compact`. On `resume`: `seconds_since_last_response`, `context_tokens`, `prompt_cache_likely_expired`, `estimated_cache_write_usd`. On `compact`: `model`, `prompt_id`. |
| `UserPromptSubmit` | `prompt`, `prompt_id`, `permission_mode` |
| `PreCompact` | `trigger` (`manual`), `custom_instructions` (the text after `/compact`), `prompt_id` |
| `SubagentStop` | `agent_id`, `agent_type`, `agent_transcript_path` (the subagent's `.jsonl`), `last_assistant_message`, plus the `Stop` fields |
| `Stop` | `last_assistant_message`, `stop_hook_active`, `background_tasks`, `session_crons`, `effort`, `permission_mode`, `prompt_id` |

A hook, or a command run from one, finds the transcript through `transcript_path` and the subagent files beside it in `<session-id>/subagents/`.
