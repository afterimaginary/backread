# Trace finder and gallery

The report's gallery shows a few real traces, one per pattern, so a reader can see what the arms actually did. Each is picked from candidates that a mechanical rule finds in the main run. Nothing is judged. The code is `backread_exp.gallery`.

## Finding candidates

```sh
uv run python -m backread_exp find-traces --pattern rescued [--runs results/runs] [--limit N]
```

This lists every question in the main run (every `main-*` run directory, as `report` finds them) that fits the pattern, in case order, then cycle and question key. Each candidate is printed under its trace reference, `<run>/traces.jsonl.gz:<line>`: the trace's line in its run's trace file, counted from 1. Below that come the question, each arm's answer with its verdict and searches, and the correct answer.

| Pattern | Rule | Trace it is about | Compared with |
| --- | --- | --- | --- |
| `rescued` | `summary` answered wrong, `search` answered right, and one of `search`'s searches returned every part of the correct answer. Questions whose answer is "not stated" or none of the options are left out | `search` | `summary` |
| `decoy` | A search arm gave a stale or trap answer, and one of its searches returned a stale or trap value | that arm | — |
| `confident-wrong` | A search arm answered wrong without searching, and its answer was not "not stated" | that arm | — |
| `big-summary-won` | `summary-big` answered right while `summary` and `search` both answered wrong | `summary-big` | `summary`, `search` |
| `nudge-fixed-stale` | `search` gave a stale answer, and `search-nudged` searched at least once and answered right | `search-nudged` | `search` |

Right and wrong are as in [metrics](metrics.md): right is a usable answer that scores exactly 1. Every trace in a candidate must have a usable answer. A search result holds a value when the value appears in its excerpts as a whole token, ignoring case and runs of whitespace. Whole means not inside a longer word, number or identifier: "15" isn't held by "2026-01-15", "99.9" isn't held by "99.95", and the turn ids before each excerpt don't count. A sentence's full stop may follow the value. The rules need every part of a list answer from one search, not spread over several. The values come from CompactBench's question: its correct answer, and its `stale` and `traps` lists. Calls refused after the third search don't count as searches. `decoy` and `confident-wrong` can give one candidate for each search arm on the same question.

## Picking and rendering

The picks are a JSON list in `results/gallery-picks.json`, one object per entry and at most one per pattern, in the order they appear:

```json
[
  {
    "pattern": "rescued",
    "trace": "main-claude-haiku-5-5/traces.jsonl.gz:161",
    "picked": "The first candidate where ...",
    "why": "One sentence on why this trace matters."
  }
]
```

`trace` is the reference `find-traces` printed. `picked` states how the trace was chosen among its pattern's candidates: the first, in the order `find-traces` lists them, that meets a stated condition. `why` says why the trace matters. Those two are the only text a person writes. `make report` renders `results/gallery.md` whenever the picks file exists, and refuses a pick whose trace no longer fits its pattern. The gallery opens with the rules above. Each entry then has:

- the case, cycle and question key, with a link to every trace it shows, labelled with the arm and line;
- the question;
- the relevant line of each memory involved: the 1,024-token one for `summary` and the search arms, and the 4,096-token one for `summary-big`;
- each search's query, the turns it returned (marked when they hold a correct, stale or trap value), and the full excerpts in a collapsed block;
- each arm's answer, with option letters shown beside their text, and whether it was right, stale, a trap or "not stated";
- the correct answer, then the `picked` and `why` sentences.

**The memory line** is picked mechanically. Only the question's distinctive words count: words of four or more letters, minus common question words, that appear on at most a quarter of the memory's lines, or on one line in a memory of fewer than eight (so a project name on every line doesn't count). Among lines sharing a distinctive word, the first line holding part of the correct answer wins. Failing that, the first holding a stale or trap value wins. Failing that, the line sharing the most distinctive words wins, if it shares at least two. If no line qualifies, the entry says so. That can mean the memory left the question out, or that its line words it differently: a choice question often names its subject only in the options, so a rule the memory does hold can share no word with the question.

## The five picks

The main run's picks, and the condition each was the first candidate to meet:

| Pattern | Picked by | Trace |
| --- | --- | --- |
| `rescued` | `summary` said "not stated", the 1,024-token memory shows no line, and `search` searched once, getting back the correct answer and no stale or trap value | `search`, line 161 |
| `decoy` | `search` gave a stale answer after one search that returned both the correct value and a stale or trap value | `search`, line 966 |
| `confident-wrong` | the 1,024-token memory's line holds a stale or trap value and not the correct answer | `search`, line 4655 |
| `big-summary-won` | the 4,096-token memory's line holds the correct answer, the 1,024-token memory shows no line, and `search` made no searches | `summary-big`, line 8530 |
| `nudge-fixed-stale` | `search` made no searches, and one of `search-nudged`'s searches returned every part of the correct answer | `search-nudged`, line 9633 |

The conditions were written after reading the candidates, to favour traces a reader can follow at a glance: one search where one is enough, and no searching where the point is that the agent didn't look. Given a condition, the pick is mechanical. "Shows no line" means the memory-line rule found none, not that the memory lacks the fact: its line may word the subject differently, as in the `big-summary-won` and `nudge-fixed-stale` picks, whose `why` sentences quote it. `find-traces` gives the candidate counts.

Trace links point at the gzipped trace file, relative to `gallery.md`'s directory; GitHub can't open a line inside it, so the link text names the line. A trace is printed with:

```sh
gzip -dc results/runs/main-claude-haiku-5-5/traces.jsonl.gz | sed -n 58p
```
