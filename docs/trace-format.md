# Trace format

Every question a reader answers leaves one JSON line, so every score in the report can be re-checked from saved data alone. The code is `backread_exp.trace`; this page is the format.

## Files

A run is one directory holding two files:

| File | One line per | Written |
| --- | --- | --- |
| `traces.jsonl.gz` | question answered | when the question is scored |
| `contexts.jsonl.gz` | distinct context a reader saw in this run | the first time a trace needs it |

While a run is open the files are plain `traces.jsonl` and `contexts.jsonl`, flushed after every line, so an interrupted run loses at most the line being written. Closing the run gzips both (no timestamp or file name in the gzip header, so the same lines always give the same bytes) and removes the plain files.

Lines are UTF-8 JSON, one object per line, in the order written. Under concurrency that is completion order, not grid order.

## Contexts

A context is the text the reader was given before the question: the memory for the `summary` arms, the whole conversation for `ceiling`, and so on. It is stored once per run under its reference, the SHA-256 of its UTF-8 bytes in lowercase hex:

```json
{"ref": "9f2c…e41a", "text": "## Decisions\n- Staging uses port 8443.\n…"}
```

A 60,000-token conversation asked about 19 times is one line in `contexts.jsonl.gz` and 19 references in `traces.jsonl.gz`. A trace is never written before its context, so every reference resolves.

## Trace fields

| Field | Type | Meaning |
| --- | --- | --- |
| `schema` | int | Format version, currently `1`. Readers refuse any other. |
| `run_id` | string | The run this trace belongs to. |
| `arm` | string | `floor`, `summary`, `summary-big`, `search`, `search-nudged` or `ceiling`. |
| `model` | string | The reader model, for example `claude-haiku-5-5`. |
| `effort` | string | The reader's effort setting: `low`, `medium`, `high`, `xhigh` or `max`. |
| `case_id` | string | The CompactBench case. |
| `cycle` | int | The compaction cycle the question was asked after, from 0. |
| `question_key` | string | CompactBench's probe key, stable across cycles. |
| `family` | string | The question's failure family. |
| `context_ref` | string | The SHA-256 of the context the reader saw; look it up in `contexts.jsonl.gz`. |
| `tool_calls` | list | Every tool call in order: `id`, `name`, `input` (the arguments object) and `result` (the text sent back, including the message that the search limit is reached). Empty for arms without a tool. |
| `replies` | list | Every raw model reply in order, exactly as the API returned it: content blocks (thinking, text, tool use), `stop_reason`, `stop_details`, `usage` and so on. A refusal is a reply with `stop_reason` `"refusal"`. |
| `answer` | any | The parsed answer handed to the scorer: a string, a list of strings, or `null` if none could be parsed. |
| `result` | object | CompactBench's `ProbeResult` for that answer: `key`, `category`, `format`, `origin_cycle`, `score`, `answered`, `stale`, `abstained`, `expects_abstention`, `stale_possible`, `trapped`, `trap_possible`, `family`, `oracle_score`, `null_score`. See [scoring notes](scoring-notes.md). |
| `usage` | object | Tokens summed over every request for the question: `input` (uncached), `cache_write`, `cache_read`, `output` (thinking included). Per-request usage is in `replies`. |
| `usd` | number | What the question cost, in US dollars. |
| `started_at`, `finished_at` | string | ISO 8601 timestamps with time zone. |

The question text is not stored: it is CompactBench's rendering of the probe, which is fixed by the case, cycle and question key.

## Resuming

A run is resumed by opening a writer on the same directory. It unpacks the gzipped files, drops a torn last line if the run was interrupted, and reports every (arm, case, cycle, question key) that already has a trace, so the runner skips it. Writing a second trace for the same question raises an error, so a resumed run cannot duplicate one.
