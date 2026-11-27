"""The five pilot gates, checked from the pilot's traces and written to `results/pilot-gates.json`.

The full run refuses to start unless that file says pass for the current harness: the gates are
stored with `harness_hash()`, a hash of the code that decides what a reader is sent and how its
answer is scored, and `gates_passed` checks both. Before any gate counts, the run must be the
pilot PLAN.md describes: every arm, on the main set for the first 3 cases, on the pilot model.

    uv run python -m backread_exp.gates --pilot RUN_DIR... [--estimate-usd X]
        [--out results/pilot-gates.json]

The gates are written only for traces made under the checkout's harness: the command refuses
when any run directory's `run.json` records another harness hash, since a passing file stamped
with the current hash would let the full run start on traces made by different code.

The estimate is the one printed before the pilot started: by default the `total_usd` of each
run directory's `pilot-estimate.json`, summed. The runner writes that file each time it starts a
run of at most `PILOT_CASES` cases, beside `estimate.json`, which every start rewrites. So when
the full run resumes the pilot's directory, `estimate.json` moves to the full run's estimate and
`pilot-estimate.json` keeps the pilot's.

Only traces of the first `PILOT_CASES` cases in case order count: once the full run has resumed
the pilot's directory, the later cases' traces are the full run's, which could only start after
a pass for this harness. So recomputing the gates afterwards gives what they gave before.

Gate thresholds are PLAN.md's and are compared exactly. The file format is in docs/metrics.md.
"""

import argparse
import hashlib
import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from fractions import Fraction
from pathlib import Path
from typing import Any

from backread_exp.analyze import (
    ARMS,
    QuestionKey,
    Run,
    exact_score,
    family_scores,
    is_usable,
    make_run,
    manifest_case_order,
    question_key,
)
from backread_exp.sample import read_manifest, select
from backread_exp.scoring import ProbeFormat, schema_key
from backread_exp.trace import Trace, read_traces

PILOT_MODEL = "claude-haiku-5-5"
PILOT_EFFORT = "high"
PILOT_CASES = 3
PILOT_ESTIMATE_FILE = "pilot-estimate.json"
"""The estimate a run was last started with at pilot size, which the cost gate reads."""
RUN_INFO_FILE = "run.json"
"""`run.RUN_INFO`, repeated because `run` imports this module."""

FLOOR_MAX = Fraction(1, 10)
CEILING_MIN = Fraction(88, 100)
CEILING_FAMILY_MIN = Fraction(70, 100)
USABLE_MIN = Fraction(95, 100)
COST_FACTOR = Fraction(3, 2)

ROOT = Path(__file__).resolve().parents[2]

HARNESS_FILES = (
    "src/backread/search.py",
    "src/backread_exp/arms.py",
    "src/backread_exp/compact.py",
    "src/backread_exp/dataset.py",
    "src/backread_exp/model.py",
    "src/backread_exp/reader.py",
    "src/backread_exp/run.py",
    "src/backread_exp/sample.py",
    "data/question-sets.csv",
    "src/backread_exp/scoring.py",
    "src/backread_exp/trace.py",
)
"""What a reader is sent, how it is called and how its answer is scored and saved: the prompts
(in `arms`), how memories are produced, the reader loop, the model client, search, the runner,
the question sets, scoring and traces. Analysis, costing and charts are left out, since changing
them changes no trace."""


def harness_hash(root: Path = ROOT) -> str:
    """SHA-256 over each harness file's path and bytes, in the order listed."""
    digest = hashlib.sha256()
    for name in HARNESS_FILES:
        digest.update(name.encode() + b"\0")
        digest.update((root / name).read_bytes() + b"\0")
    return digest.hexdigest()


def _floor_gate(run: Run) -> dict[str, Any]:
    traces = run.arms.get("floor", ())
    value = exact_score(traces) if traces else None
    return {
        "pass": value is not None and value <= FLOOR_MAX,
        "score": None if value is None else float(value),
        "max": float(FLOOR_MAX),
    }


def _ceiling_gate(run: Run) -> dict[str, Any]:
    traces = run.arms.get("ceiling", ())
    value = exact_score(traces) if traces else None
    families = family_scores(traces)
    return {
        "pass": value is not None
        and value >= CEILING_MIN
        and all(v >= CEILING_FAMILY_MIN for v in families.values()),
        "score": None if value is None else float(value),
        "min": float(CEILING_MIN),
        "family_scores": {family: float(v) for family, v in families.items()},
        "family_min": float(CEILING_FAMILY_MIN),
    }


def _usable_gate(run: Run) -> dict[str, Any]:
    by_arm: dict[str, Any] = {}
    for arm in ARMS:
        traces = run.arms.get(arm, ())
        usable = sum(is_usable(t) for t in traces)
        by_arm[arm] = {
            "usable": usable,
            "questions": len(traces),
            "share": usable / len(traces) if traces else None,
        }
    return {
        "pass": all(
            a["questions"] and Fraction(a["usable"], a["questions"]) >= USABLE_MIN
            for a in by_arm.values()
        ),
        "min_share": float(USABLE_MIN),
        "by_arm": by_arm,
    }


def _caching_gate(run: Run) -> dict[str, Any]:
    """Every `ceiling` request but the first per case, cycle and answer schema read the cache.

    The API caches the answer schema with the prompt, so each schema has its own cached prefix
    (`scoring.schema_key`; PLAN.md, Deviations). A case, cycle and schema's questions are taken in
    the order they started; the first request of the first question writes the cache, and every
    later request, retries included, must read it.
    """
    groups: dict[tuple[str, int, str], list[Trace]] = defaultdict(list)
    for trace in run.arms.get("ceiling", ()):
        schema = schema_key(ProbeFormat(trace.result.format))
        groups[(trace.case_id, trace.cycle, schema)].append(trace)
    checked = 0
    misses: list[dict[str, Any]] = []
    for (case_id, cycle, _), traces in groups.items():
        traces = sorted(traces, key=lambda t: t.started_at)
        requests = [(t.question_key, i, reply) for t in traces for i, reply in enumerate(t.replies)]
        for key, index, reply in requests[1:]:
            checked += 1
            usage: dict[str, Any] = reply.get("usage") or {}
            if not usage.get("cache_read_input_tokens"):
                misses.append(
                    {"case_id": case_id, "cycle": cycle, "question_key": key, "reply": index}
                )
    return {
        "pass": bool(groups) and not misses,
        "requests_checked": checked,
        "without_cache_read": misses,
    }


def pilot_questions() -> list[QuestionKey]:
    """The pilot's questions: the main set for the first 3 cases in case order."""
    return [(e.case_id, e.cycle, e.key) for e in select(read_manifest(), "main", PILOT_CASES)]


def _pilot_check(run: Run, expected: Sequence[QuestionKey]) -> dict[str, Any]:
    """The run is the pilot: the pilot model and effort, and every arm on exactly its questions."""
    wanted = set(expected)
    by_arm: dict[str, Any] = {}
    for arm in ARMS:
        have = {question_key(t) for t in run.arms.get(arm, ())}
        by_arm[arm] = {"missing": len(wanted - have), "extra": len(have - wanted)}
    return {
        "pass": run.model == PILOT_MODEL
        and run.effort == PILOT_EFFORT
        and all(a["missing"] == 0 and a["extra"] == 0 for a in by_arm.values()),
        "model": run.model,
        "effort": run.effort,
        "expected_model": PILOT_MODEL,
        "expected_effort": PILOT_EFFORT,
        "questions": len(wanted),
        "by_arm": by_arm,
    }


def _cost_gate(run: Run, estimate_usd: float) -> dict[str, Any]:
    measured = sum(t.usd for traces in run.arms.values() for t in traces)
    estimate = Fraction(estimate_usd)
    low, high = estimate / COST_FACTOR, estimate * COST_FACTOR
    return {
        "pass": low <= Fraction(measured) <= high,
        "estimate_usd": estimate_usd,
        "measured_usd": measured,
        "low_usd": float(low),
        "high_usd": float(high),
    }


def pilot_gates(
    run: Run, estimate_usd: float, harness: str, expected: Sequence[QuestionKey]
) -> dict[str, Any]:
    """Check the five gates on the pilot run, whose questions should be `expected`.

    The whole file passes only if the run is the pilot (`pilot`) and every gate passes. `harness`
    is stamped as given: check the run was made under it first, with `check_harness`.
    """
    if not estimate_usd > 0:
        raise ValueError(f"the pilot estimate must be above zero, not {estimate_usd}")
    pilot = _pilot_check(run, expected)
    gates = {
        "floor": _floor_gate(run),
        "ceiling": _ceiling_gate(run),
        "usable": _usable_gate(run),
        "caching": _caching_gate(run),
        "cost": _cost_gate(run, estimate_usd),
    }
    return {
        "pass": pilot["pass"] and all(gate["pass"] for gate in gates.values()),
        "harness_hash": harness,
        "model": run.model,
        "effort": run.effort,
        "run_ids": list(run.run_ids),
        "cases": list(run.cases),
        "pilot": pilot,
        "gates": gates,
    }


def gates_passed(path: Path, harness: str) -> bool:
    """Whether the gates file at `path` says pass for this harness hash."""
    if not path.exists():
        return False
    gates = json.loads(path.read_text(encoding="utf-8"))
    return gates.get("pass") is True and gates.get("harness_hash") == harness


class HarnessMismatchError(Exception):
    """A pilot run was made under a different harness from the checkout's."""


def check_harness(run_dirs: Sequence[Path], harness: str) -> None:
    """Refuse unless every run directory's `run.json` records `harness` as its harness hash."""
    for run_dir in run_dirs:
        path = run_dir / RUN_INFO_FILE
        if not path.exists():
            raise HarnessMismatchError(f"{path} is missing, so the run's harness is unknown")
        try:
            recorded = json.loads(path.read_text(encoding="utf-8")).get("harness_hash")
        except (ValueError, AttributeError):
            raise HarnessMismatchError(f"{path} is not a run's info") from None
        if recorded != harness:
            raise HarnessMismatchError(
                f"{run_dir} was run under harness {str(recorded)[:12]}, not the checkout's "
                f"{harness[:12]}: its traces can't pass the gates for this harness"
            )


def save_pilot_estimate(run_dir: Path, estimate: Mapping[str, Any]) -> None:
    """Save the estimate a pilot-sized run was started with, for the cost gate to read."""
    path = run_dir / PILOT_ESTIMATE_FILE
    partial = path.with_name(path.name + ".partial")
    partial.write_text(json.dumps(dict(estimate), indent=2, ensure_ascii=False) + "\n", "utf-8")
    partial.replace(path)


def saved_estimate(run_dirs: Sequence[Path]) -> float:
    """The estimate printed before the pilot started: each run directory's `total_usd`, summed."""
    total = 0.0
    for run_dir in run_dirs:
        path = run_dir / PILOT_ESTIMATE_FILE
        if not path.exists():
            raise FileNotFoundError(f"{path} is missing; pass --estimate-usd")
        total += float(json.loads(path.read_text(encoding="utf-8"))["total_usd"])
    return total


def load_pilot(run_dirs: Sequence[Path], case_order: Sequence[str]) -> tuple[Run, int]:
    """The traces of the first `PILOT_CASES` cases as a run, and how many traces were left out."""
    pilot_cases = set(case_order[:PILOT_CASES])
    traces = [trace for run_dir in run_dirs for trace in read_traces(run_dir)]
    kept = [trace for trace in traces if trace.case_id in pilot_cases]
    return make_run(kept, case_order), len(traces) - len(kept)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m backread_exp.gates", description=__doc__)
    parser.add_argument("--pilot", nargs="+", type=Path, required=True, help="pilot run dirs")
    parser.add_argument(
        "--estimate-usd", type=float, help=f"overrides the run directories' {PILOT_ESTIMATE_FILE}"
    )
    parser.add_argument("--out", type=Path, default=Path("results/pilot-gates.json"))
    args = parser.parse_args(argv)
    harness = harness_hash()
    try:
        check_harness(args.pilot, harness)
    except HarnessMismatchError as error:
        raise SystemExit(f"pilot gates: {error}") from None
    estimate = args.estimate_usd if args.estimate_usd is not None else saved_estimate(args.pilot)
    run, left_out = load_pilot(args.pilot, manifest_case_order())
    gates = pilot_gates(run, estimate, harness, pilot_questions())
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(gates, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"pilot gates: {'pass' if gates['pass'] else 'FAIL'}")
    if left_out:
        print(f"  left out {left_out:,} traces of cases after the first {PILOT_CASES}")
    print(f"  pilot run: {'pass' if gates['pilot']['pass'] else 'FAIL'}")
    for name, gate in gates["gates"].items():
        print(f"  {name}: {'pass' if gate['pass'] else 'FAIL'}")


if __name__ == "__main__":
    main()
