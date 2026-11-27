"""Fail if PLAN.md changed after the `plan-frozen` tag anywhere but by adding Deviations.

Compares PLAN.md in the working tree with PLAN.md at the tag. Everything above the `## Deviations`
heading must be unchanged, and every Deviations entry at the tag must still be there (only the
`- None yet.` placeholder may go). Before the tag exists the plan isn't frozen yet, so the check
passes. A shallow clone may be missing the tag, so the check refuses to run in one rather than
pass by mistake.

Run from anywhere inside the repository: `uv run python scripts/check_plan_frozen.py`.
"""

import difflib
import subprocess
import sys
from pathlib import Path

TAG = "plan-frozen"
TAG_REF = f"refs/tags/{TAG}"
PLAN = "PLAN.md"
DEVIATIONS = "## Deviations"
PLACEHOLDER = "- None yet."


def git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], capture_output=True, encoding="utf-8", check=False)


def split(text: str) -> tuple[list[str], list[str]]:
    """The lines above the Deviations heading, and the lines from it on. With no such heading,
    every line is above it."""
    lines = text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if line.rstrip() == DEVIATIONS:
            return lines[:i], lines[i:]
    return lines, []


def removed_deviations(before: list[str], after: list[str]) -> list[str]:
    """Deviations lines at the tag that are gone now, other than blanks and the placeholder."""
    kept = {line.rstrip() for line in after}
    return [
        line
        for line in before
        if line.strip() and line.rstrip() != PLACEHOLDER and line.rstrip() not in kept
    ]


def main() -> int:
    if git("rev-parse", "--is-shallow-repository").stdout.strip() != "false":
        print(f"check_plan_frozen: needs a full clone with tags (not shallow) to find {TAG}")
        return 1
    if git("rev-parse", "--quiet", "--verify", f"{TAG_REF}^{{commit}}").returncode != 0:
        print(f"check_plan_frozen: no {TAG} tag yet, so {PLAN} is not frozen")
        return 0

    root = Path(git("rev-parse", "--show-toplevel").stdout.strip())
    at_tag = git("show", f"{TAG_REF}:{PLAN}")
    if at_tag.returncode != 0:
        print(f"check_plan_frozen: {PLAN} is missing at {TAG}")
        return 1
    current_path = root / PLAN
    current = current_path.read_text(encoding="utf-8") if current_path.exists() else ""

    (frozen_before, deviations_before), (frozen_after, deviations_after) = (
        split(at_tag.stdout),
        split(current),
    )
    if frozen_before != frozen_after:
        print(f"check_plan_frozen: {PLAN} changed above '{DEVIATIONS}' since {TAG}.")
        print("Only the Deviations section may change after the tag. Record the change there.\n")
        sys.stdout.writelines(
            difflib.unified_diff(frozen_before, frozen_after, f"{PLAN}@{TAG}", PLAN)
        )
        return 1
    removed = removed_deviations(deviations_before, deviations_after)
    if removed:
        print(f"check_plan_frozen: Deviations entries recorded at {TAG} were removed:\n")
        sys.stdout.writelines(removed)
        return 1
    print(f"check_plan_frozen: {PLAN} matches {TAG} above '{DEVIATIONS}'")
    return 0


if __name__ == "__main__":
    sys.exit(main())
