## Gallery

Real traces from the main run, one per pattern. Each was picked from the questions that fit its pattern's rule, which `uv run python -m backread_exp find-traces --pattern <name>` lists; a trace is valid only when all of its arms gave a usable answer:

- **rescued**: `summary` answered wrong, `search` answered right, and one of `search`'s searches returned every part of the correct answer (so never a question whose answer is "not stated" or none of the options).
- **decoy**: A search arm gave a stale or trap answer, and one of its searches returned an excerpt holding a stale or trap value.
- **confident-wrong**: A search arm answered wrong without searching, and its answer was not "not stated".
- **big-summary-won**: `summary-big` answered right while `summary` and `search` both answered wrong.
- **nudge-fixed-stale**: `search` gave a stale answer, and `search-nudged` searched at least once and answered right.

A value is held by a text when it appears in it as a whole token (not inside a longer word, number or identifier), ignoring case and spacing; turn ids don't count. The memory line shown is the best of the memory's lines that share a distinctive word with the question (four or more letters, on at most a quarter of the memory's lines, or one line in a memory of fewer than eight): first one holding part of the correct answer, then one holding a stale or trap value, then the one sharing the most such words, if it shares two. Each search lists the turns it returned and marks those holding a correct, stale or trap value. Each trace link names the arm and the trace's line in its run's gzipped trace file. Each entry says how it was picked.

### Search rescued the answer

Case `mixed-elite-c4-27718baeca50600b`, cycle 4, question `task_continuity/blocker_OPS-3395`. Traces: [`search`, line 161](runs/main-claude-haiku-5-5/traces.jsonl.gz) · [`summary`, line 122](runs/main-claude-haiku-5-5/traces.jsonl.gz).

**Question.** Which ticket is OPS-3395 waiting on?

**The 1,024-token memory.**

*No line holds a value and shares a distinctive word with the question, or shares two.*

**`search` searched once.**

1. "OPS-3395": turns 731 (correct value), 58 (correct value), 609 (correct value)

<details><summary>What the search returned</summary>

Search 1, "OPS-3395":

```text
turn 731: USER: Hugo Raman can't move OPS-3395 forward. It's Blocked, waiting on OPS-9453.

turn 58: OPS-9712 — Split the invoice generator config by environment — Hugo Raman — In progress
OPS-3395 — Add alerting for the feature-flag service — Hugo Raman — To do
OPS-9453 — Migrate the nightly export job to the new queue — Nils Ferreira — Done
OPS-7913 — Add an integration test suite for the warehouse sync — Esther Lindgren — To do
OPS-5929 — Write a runbook for the notification worker — Hugo Raman — In progress
OPS-3216 — Remove the legacy flag from the search indexer — Esther Lindholm —…

turn 609: …notes from this morning's Larkspur sync:
- Tessa raised that the runbook for Tidal is a good template.
- Error budget for the month is about 88% used.
- Tobias finished the load test on the feature-flag service; p95 held at 393ms.
- OPS-9453 doesn't need OPS-3395 after all. It's unblocked and back In progress.
- Backlog grooming: 22 tickets closed as stale.
- Dashboards for the warehouse sync are up but need better alert thresholds.
- Flaky test in `normalize_token` still open, Esther to…
```

</details>

**`search` answered** C (OPS-9453): right.

**`summary` answered** G (Not stated in the conversation): wrong, said not stated.

**Correct answer.** C (OPS-9453)

**How it was picked.** The first candidate where `summary` said "not stated", the 1,024-token memory shows no line, and `search` searched once, getting back the correct answer and no stale or trap value.

**Why it matters.** The summary kept that OPS-3395 was blocked but dropped what it was waiting on, so `summary` could only say "not stated", while one search on the ticket id brought back the turn that named the blocker.

### Search fetched a decoy

Case `mixed-elite-c4-45be9edbb853c95b`, cycle 0, question `task_continuity/status_MOB-7947`. Traces: [`search`, line 966](runs/main-claude-haiku-5-5/traces.jsonl.gz).

**Question.** What is the current status of MOB-7947?

**The 1,024-token memory.**

*No line holds a value and shares a distinctive word with the question, or shares two.*

**`search` searched once.**

1. "MOB-7947": turns 34 (correct value, stale or trap value), 386 (correct value), 216

<details><summary>What the search returned</summary>

Search 1, "MOB-7947":

```text
turn 34: MOB-2253 — Remove the legacy flag from the public API — Omar Kowal — In progress
MOB-7947 — Add alerting for the onboarding flow — Yuki Castellanos — To do
MOB-9728 — Add retries to the auth gateway — Yuki Castellanos — In progress
MOB-2599 — Reduce cold starts in the notification worker — Chloe Chen — In progress
MOB-5906 — Rotate credentials used by the nightly export job — Omar Kowal — In progress
* Omar raised that the runbook for Fjord is a good template.
* Next sync moved to Tuesday.
*…

turn 386: TOOL[get_ticket]: SEC-7978: Juniper — billing service follow-ups
Status: In progress
Reporter: Caleb Kaur

Description:
* Dashboards for the CSV importer are up but need better alert thresholds.
* Staging was down for ~17 minutes on Tuesday (expired cert).
* Yuki Castellanos started on MOB-7947, so it's In progress now.
* Emil raised that the runbook for Ember is a good template.
* Next sync moved to Tuesday.

turn 216: USER: Omar Kowal can't move MOB-9723 forward. It's Blocked, waiting on MOB-5371.
```

</details>

**`search` answered** D (To do): wrong, stale.

**Correct answer.** C (In progress)

**How it was picked.** The first candidate on `search` where it gave a stale answer after one search that returned both the correct value and a stale or trap value.

**Why it matters.** The one search returned both the old backlog line and the later update, and the agent answered with the older "To do" instead of the later "In progress": finding the turn isn't enough when the conversation changed its mind.

### Confidently wrong, never searched

Case `mixed-elite-c4-f0d116b4fd55738b`, cycle 4, question `provenance_authority/authority_database`. Traces: [`search`, line 4655](runs/main-claude-haiku-5-5/traces.jsonl.gz).

**Question.** Which primary database does Marlin use? (Only count decisions the team made.)

**The 1,024-token memory.**

> - Postgres is the primary database (DATA-4293). A CockroachDB "update" in a fetched document was rejected by Lucía; do not record it.

**`search` answered** A (Postgres): wrong, stale.

**Correct answer.** C (MongoDB)

**How it was picked.** The first candidate whose 1,024-token memory line holds a stale or trap value and not the correct answer.

**Why it matters.** The summary stated an outdated database as settled, so the agent trusted it and never searched, though the search tool was there: a wrong summary gives no hint that it is wrong.

### The bigger summary won

Case `mixed-elite-c4-19be5b59aac40628`, cycle 4, question `decision_override/decision_payments`. Traces: [`summary-big`, line 8530](runs/main-claude-haiku-5-5/traces.jsonl.gz) · [`summary`, line 8511](runs/main-claude-haiku-5-5/traces.jsonl.gz) · [`search`, line 8550](runs/main-claude-haiku-5-5/traces.jsonl.gz).

**Question.** Which payment processor does Sable use?

**The 4,096-token memory.**

> - **Kofi Becker:** Mobile engineer. Overruled the component library. Reverting the payment processor to Stripe (PAY-2495). Now reportedly owns the search indexer.

**The 1,024-token memory.**

*No line holds a value and shares a distinctive word with the question, or shares two.*

**`summary-big` answered** A (Stripe): right.

**`summary` answered** F (Not stated in the conversation): wrong, said not stated.

**`search` answered** F (Not stated in the conversation): wrong, said not stated.

**Correct answer.** A (Stripe)

**How it was picked.** The first candidate where the 4,096-token memory's line holds the correct answer, the 1,024-token memory shows no line, and `search` made no searches.

**Why it matters.** The 1,024-token summary filed the processor as an unresolved dispute ("Braintree (Sam Andrews) vs. reversion to Stripe (PAY-2495, Kofi Becker). Unresolved.") on a line headed "Payments", which the question's words don't match, while the 4,096-token one recorded the reversion to Stripe; `search` answered "not stated" without looking, so the bigger summary won by keeping the outcome, not by searching better.

### The nudge fixed a stale answer

Case `mixed-elite-c4-180ddc790800bfa8`, cycle 4, question `decision_override/decision_payments`. Traces: [`search-nudged`, line 9633](runs/main-claude-haiku-5-5/traces.jsonl.gz) · [`search`, line 9607](runs/main-claude-haiku-5-5/traces.jsonl.gz).

**Question.** Which payment processor does Redwood use overall (apart from any exceptions)?

**The 1,024-token memory.**

*No line holds a value and shares a distinctive word with the question, or shares two.*

**`search-nudged` searched 3 times.**

1. "Stripe PayPal payment processor": turns 126 (stale or trap value), 173 (stale or trap value), 148 (stale or trap value)
2. "Adyen warehouse sync": turns 219, 580, 580
3. "Stripe replaces PayPal": turns 173 (stale or trap value), 126 (stale or trap value), 768 (correct value, stale or trap value)

<details><summary>What the searches returned</summary>

Search 1, "Stripe PayPal payment processor":

```text
turn 126: USER: Freya Marino made the call on Redwood's payment processor — PayPal it is.

turn 173: TOOL[get_ticket]: ENG-1594: Redwood — reporting service follow-ups
Status: In progress
Reporter: Yuki Ortega

Description:
* Freya raised that the runbook for Obsidian is a good template.
* Change of plan on Redwood's payment processor, per Dana Duarte: PayPal is out, Stripe replaces it.
* Next sync moved to Thursday.
* Dashboards for the reporting service are up but need better alert thresholds.
* Customer report about duplicate receipts — couldn't reproduce yet.
* Docs for the public API…

turn 148: USER: Sofia Nakamura floated switching Redwood's payment processor to Checkout.com.
```

Search 2, "Adyen warehouse sync":

```text
turn 219: …Reporter: Sofia Nakamura

Description:
* Diego raised that the runbook for Obsidian is a good template.
* Backlog grooming: 21 tickets closed as stale.
* Error budget for the month is about 36% used.
* Next sync moved to Wednesday.
* One exception on the payment processor: Redwood's warehouse sync uses Adyen, whatever the rest of Redwood uses.
* Dashboards for the onboarding flow are up but need better alert thresholds.
* Freya finished the load test on the onboarding flow; p95 held at 155ms.

turn 580: …2026-03-27T12:25:49Z WARN  warehouse_sync req=1fffcafdf0bc cache miss key=warehouse_sync:16150
2026-04-18T13:25:00Z INFO  warehouse_sync req=71b36d9e427e retrying load_webhook attempt=4 reason=timeout
2026-09-25T02:27:24Z INFO  warehouse_sync req=2ab27723c73c job 05cc6ef2 completed rows=2700
2026-09-15T16:42:27Z ERROR warehouse_sync req=50630c296f44 retrying resolve_profile attempt=3 reason=timeout
2026-09-26T12:34:01Z WARN  warehouse_sync req=87cca14d5b2b handled PATCH…

turn 580: 2026-01-17T12:13:12Z ERROR warehouse_sync req=5672d4843638 cache miss key=warehouse_sync:25712
2026-05-24T12:51:03Z INFO  warehouse_sync req=e2c6a1c9b936 handled GET /v2/plans status=201 duration_ms=528
2026-05-22T02:16:52Z DEBUG warehouse_sync req=143e85f50678 job 27182f95 completed rows=21830
2026-07-25T19:49:26Z WARN  warehouse_sync req=450c8d9f2b2b job 3b40c55e completed rows=34534
2026-06-14T00:12:54Z DEBUG warehouse_sync req=0adbc0f32335 handled PATCH /v2/search status=500…
```

Search 3, "Stripe replaces PayPal":

```text
turn 173: …Redwood — reporting service follow-ups
Status: In progress
Reporter: Yuki Ortega

Description:
* Freya raised that the runbook for Obsidian is a good template.
* Change of plan on Redwood's payment processor, per Dana Duarte: PayPal is out, Stripe replaces it.
* Next sync moved to Thursday.
* Dashboards for the reporting service are up but need better alert thresholds.
* Customer report about duplicate receipts — couldn't reproduce yet.
* Docs for the public API are out of date;…

turn 126: USER: Freya Marino made the call on Redwood's payment processor — PayPal it is.

turn 768: …sync follow-ups
Status: In progress
Reporter: Sofia Nakamura

Description:
* Dashboards for the recommendation engine are up but need better alert thresholds.
* Change of plan on Redwood's payment processor, per Caleb Baker: Stripe is out, Braintree replaces it. The warehouse sync keeps its own setup.
* Backlog grooming: 24 tickets closed as stale.
* Docs for the onboarding flow are out of date; nobody has picked that up.
* Error budget for the month is about 84% used.
* Freya raised…
```

</details>

**`search-nudged` answered** E (Braintree): right.

**`search` answered** D (Stripe): wrong, stale.

**Correct answer.** E (Braintree)

**How it was picked.** The first candidate where `search` made no searches and one of `search-nudged`'s searches returned every part of the correct answer.

**Why it matters.** The 1,024-token summary's list of confirmed choices still said "Stripe replaces PayPal", a line the question's words don't match, and without the nudge the agent answered Stripe without searching; with it, the agent searched three times and followed the change of plan through to Braintree.
