# Brief: Backread

## What this is

When a long agent session runs out of context, the harness replaces the conversation with a short summary and carries on. The summary loses things. The original conversation is still on disk.

**The question this project answers:** if an agent can search the conversation its summary replaced, does it get the lost information back, does it know when to look, and is that cheaper than keeping a bigger summary?

The project is an experiment first and a tool second. The experiment produces a written result with numbers. The tool is a small command for Claude Code that ships with the settings the experiment showed work best.

A reader should be able to open the README, see the result in one chart, understand the method in two minutes, and rerun the analysis with one command. Clarity and honesty matter more than size.

## Who it's for

- **Readers:** engineers who want a controlled measurement of agent behaviour after compaction, with the cost accounted for and the failures shown.
- **Users of the tool:** people running long Claude Code sessions that compact.

## The experiment

### Data

The public `practice` suite of [CompactBench](https://github.com/compactbench/compactbench) (suite 2.0.1, Apache 2.0). No new dataset.

- 48 cases. Each is a long synthetic working conversation: about 32,000 tokens to open, about 8,000 more per later cycle, compacted 5 times (cycles 0 to 4).
- About 19 questions per case per cycle, spread across eight failure families. Answers are exact, in four formats (`single`, `multi`, `value`, `list`), and scored mechanically.
- Each question records its family, the cycle that introduced the information, `stale` answers (correct earlier, since superseded) and `traps` (decoys).
- Turn `tags` are generation metadata and are removed before anything is indexed or shown to a model.

### One fixed compactor

Compaction is not what is being tested. Every memory comes from CompactBench's built-in `sectioned-summary` method, run with `claude-haiku-5-5` at its default settings: one model call per cycle, a summary under fixed headings, the closest built-in to what coding agents do. Memories are produced once per case, cycle and budget (1,024 and 4,096 tokens), saved, and reused by every arm.

### Arms

Every arm answers the same questions with the same reader model, one question per request. Only what the reader can see changes.

| Arm | The reader sees |
| --- | --- |
| `floor` | Nothing |
| `summary` | The memory at the 1,024-token budget |
| `summary-big` | The memory at the 4,096-token budget, no tool |
| `search` | The 1,024-token memory plus a search tool over the original conversation so far, described in one neutral sentence |
| `search-nudged` | The same, plus one sentence saying the memory may be out of date and that exact values, owners, dates and rules should be checked before answering |
| `ceiling` | The whole conversation so far |

`summary-big` is there because the fair rival to searching is spending the same tokens on a larger summary. It is never dropped.

The system prompt, the question wording (CompactBench's own rendering) and the answer format are identical across arms. The exact prompt text for every arm is frozen in `PLAN.md`.

### The search tool

- Keyword search (BM25) over the original turns up to the current cycle. No embeddings in the core experiment.
- Each call returns at most 3 snippets, each at most 500 characters, at most 1,600 characters in total, each with its turn id.
- At most 3 calls per question. After the third, the reader must answer. So a search arm can never see more than about 1,200 tokens of the original per question, against the 3,072 extra tokens `summary-big` gets.
- The search code is one module with no dependencies and no knowledge of the benchmark, because the Claude Code tool reuses it.

### What to measure

For each arm, overall and by question family:

- **Score**, using CompactBench's scoring functions and its family-balanced average, with a 95% interval from resampling whole cases. Differences between arms are paired by case.
- **Stale-answer rate and trap rate.**
- **Summary state**, per question, taken from the `summary` arm: *held* (answered correctly), *missing* (the reader said "not stated" when an answer existed), *misled* (the reader gave a stale, trap or other wrong answer). This separates "the summary left it out" from "the summary got it wrong".
- **Search behaviour:** the share of questions with at least one search, the number of searches, and the recovery rate (share answered correctly), each split by summary state.
- **Cost:** input, cached input and output tokens per question, dollars per question, and dollars per correct answer.
- **First cycle versus last cycle.**

### Hypotheses

These are copied into `PLAN.md` with their pass conditions and committed before any paid run. They are not edited afterwards; surprises go in the report.

1. `search` beats `summary` on score. *Passes if* the paired difference is above zero and its 95% interval excludes zero.
2. Under the neutral prompt, searching fixes left-out information far more than it fixes wrong information, because the reader doesn't search when the summary looks complete. *Passes if*, in the `search` arm, the recovery rate on *missing* questions is at least 20 points above the recovery rate on *misled* questions, and the search rate is higher on *missing* than on *misled*.
3. `search-nudged` lowers the stale-answer rate and costs noticeably more. *Passes if* its stale-answer rate is below `search`'s with the interval excluding zero, and its mean tokens per question are at least 1.25 times `search`'s.
4. `summary-big` closes part of the gap. *Passes if* it scores above `summary` and below `ceiling`. Whether searching still wins per token is the open question: the report gives score and dollars per correct answer for `search` and `summary-big` side by side and says which won.

Any of these may turn out false. A clear negative result is a good outcome. Prompts are not tuned until a hypothesis passes.

### Models and size

- **Main run:** `claude-haiku-5-5` at effort `high`, the reader setting CompactBench pins, so the `floor`, `ceiling` and `summary` arms can be checked against its published numbers. All six arms, all 48 cases, all questions at cycle 0 and cycle 4 (about 38 per case).
- **Repeat of the `summary` arm:** the `summary` arm is run a second time on the same questions. Models can't be made deterministic, so this measures how often the same question gets a different answer. Summary state always comes from the first run; the report gives the flip rate next to every result that depends on it.
- **Second model:** `claude-sonnet-5-5` at effort `medium` (moved to `high` after the pilot; see PLAN.md, Deviations) on the `summary`, `summary-big`, `search` and `search-nudged` arms: all 48 cases, cycle 4 only, one seeded question per family (8 per case, 384 per arm). This shows whether a stronger model searches differently. It supports overall comparisons between arms; it is too small for per-family conclusions and the report says so.
- **Sizing rule:** cases are taken in a fixed seeded order. After the pilot, the estimator is recalibrated with measured tokens. If the projected cost of the whole core grid is above $60, the second-model run shrinks first (48, then 24, then 12 cases), then the main run (48, 32, 24, 16, 12 cases). Fewer than 12 cases is not allowed.
- The conversation prefix in the `ceiling` arm is sent with prompt caching: the first question for each case and cycle writes the cache, and the rest read it. Without this the arm costs about five times more.

## The tool

A small command-line tool, `backread`, for Claude Code sessions. It reuses the search module.

- `backread search "<words>"` searches the current session's transcript from before the last compaction, including tool results and subagent transcripts, and prints a few capped snippets, each with a handle.
- `backread get <handle>` prints one record in full, with a size cap.
- A Claude Code plugin wraps it: a short skill telling the agent when to use it, and a hook that runs after compaction and adds one line to context. That line is the wording from whichever search arm did best.

It reads files Claude Code already writes, builds its index when first asked, and runs no background process.

Claude Code's transcript format is undocumented and changes between versions. The parser is tested against transcript files captured from one installed version, stored under that version number with usernames, home paths and hostnames removed, and the README states the tested version.

## Milestones

**0. Spike (no paid calls).** Load the dataset. Confirm CompactBench's scorer imports and scores one question; if it doesn't, write a scorer from the methodology page and unit-test every format. Confirm how to produce memories at both budgets. Write `PLAN.md`. *Done when* one case loads, one question is scored, and `PLAN.md` is committed and tagged.

**1. Harness with a fake model.** The runner, all six arms, the search module, memory production, trace logging (one JSON line per question: arm, a reference to what the reader saw, every tool call and result, the raw reply, answer, score, tokens, cost), the analysis, and a cost estimator. Everything runs end to end against a scripted fake model. *Done when* `make test` passes offline and `make estimate` prints expected tokens and dollars for the real run.

**2. Pilot.** A real run on the first 3 cases, all six arms. It passes when all of these hold:

- `floor` scores at most 0.10 overall.
- `ceiling` scores at least 0.88 overall, with no family below 0.70.
- At least 95% of questions get a usable answer in every arm.
- `ceiling` requests after the first per case and cycle show cached input tokens.
- Measured cost is within 1.5 times the estimate.

For orientation, CompactBench publishes a ceiling of 0.92 to 0.99 per family and a floor of 0.00 for this reader on its ranked set. The gates are checked by code: the pilot writes a pass/fail file, and the full run refuses to start without a pass. If a check fails, the harness is fixed and the pilot is run again. If the harness is unchanged after a pass, the pilot's traces count toward the main run. *Done when* the pilot passes and `docs/pilot.md` records every gate with its number.

**3. Full run and report.** Run the grid. Write `REPORT.md`: the question, the method, a results table with intervals, one main chart, the cost table, and a gallery of four or five real traces chosen to teach (search rescued the answer, search fetched a decoy, the reader was confidently wrong and never searched, the bigger summary won). End with limitations and next steps. *Done when* `make report` regenerates every number, table and chart from saved traces.

**4. The tool.** `backread` and its plugin, with tests against captured transcripts. *Done when* it works in a real compacted session and the README shows a short example.

**5. README.** Lead with the finding and the chart. Then how to rerun it, what it costs, and the tool. *Done when* someone who has never seen the project can follow it.

If time runs short, Milestone 4 is cut before anything in Milestone 3.

## Rules

- **Every paid run prints its estimate first and stops at its hard cap.** Each run is given a spend cap when it starts. The code also keeps a project-wide ledger of every paid call and refuses to go past 100 US dollars in total. The core grid is planned to cost under 60.
- **The pilot must pass its floor and ceiling checks before the full run starts.** The runner enforces this.
- No API key is ever committed. It is read from the environment.
- Python, managed with `uv`. Few dependencies. One provider (Anthropic) plus the fake model. No agent framework: the reader loop is a few dozen lines and should be readable.
- Every raw model reply is saved. A score nobody can re-check doesn't count.
- No judge model anywhere. All scoring is mechanical.
- Results are reported as they are. If an arm underperforms, the report says so and shows examples.
- The report says plainly that the conversations are synthetic, that the reader is answering questions and not doing a long task, and that results from this project's reader are not comparable to CompactBench's leaderboard.

## Not in scope

- A new benchmark or dataset.
- Embedding or "semantic" search in the core experiment. One optional follow-up arm may be run after the report is complete, clearly marked as an extra and outside the hypotheses.
- An MCP server. The tool is a command plus a skill.
- Comparing compaction methods.
- Live multi-hour agent sessions as part of the experiment.
- Memory across sessions. This is about one session and what its summary dropped.
