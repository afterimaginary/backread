# Anthropic API replies

Response bodies the client tests in `tests/test_model.py` serve over an in-memory transport. Bodies only: no headers, request ids or organization ids.

| File | Source |
| --- | --- |
| `text.json` | Real: the pilot's `ceiling` answer to `reference_resolution/pick_3_log_archival` (case `mixed-elite-c4-600e64339fa1c0b3`, cycle 0), read from its cache |
| `tool_use.json` | Real: the pilot's first `search` reply to `conditional_scope/until_freeze` (case `mixed-elite-c4-24abb600bfb308a0`, cycle 0), one search |
| `tool_use_parallel.json` | Real: the pilot's first `search` reply to `numeric_precision/fact_incident` (case `mixed-elite-c4-27718baeca50600b`, cycle 4), two searches in one reply |
| `refusal.json` | Hand-written in the shape of the real replies; no run has been refused |
| `rate_limit_error.json`, `overloaded_error.json`, `invalid_request_error.json` | Hand-written; traces keep only replies, never error bodies |

The real replies are copied from `results/runs/pilot-1-69c269f/traces.jsonl.gz` unchanged except for their ids: the message id becomes `msg_fixture_<file>` and each tool call id `toolu_fixture_<file>_<n>`. `test_real_fixtures_match_the_pilot_traces` checks each one against its trace.
