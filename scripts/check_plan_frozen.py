"""Fail if anything above the Deviations section of PLAN.md changed after the `plan-frozen` tag.

Compares PLAN.md in the working tree with PLAN.md at the tag, up to the `## Deviations` heading.
Before the tag exists the plan isn't frozen yet, so the check passes. A shallow clone may be
missing the tag, so the check refuses to run in one rather than pass by mistake.

Run from anywhere inside the repository: `uv run python scripts/check_plan_frozen.py`.
"""

import difflib
import subprocess
import sys
from pathlib import Path

TAG = "plan-frozen"
PLAN = "PLAN.md"
DEVIATIONS = "## Deviations"


def git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=False)


def frozen_part(text: str) -> list[str]:
    """The lines above the Deviations heading, or every line if there is no such heading."""
    lines = text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if line.rstrip() == DEVIATIONS:
            return lines[:i]
    return lines


def main() -> int:
    if git("rev-parse", "--is-shallow-repository").stdout.strip() != "false":
        print(f"check_plan_frozen: needs a full clone with tags (not shallow) to find {TAG}")
        return 1
    if git("rev-parse", "--quiet", "--verify", f"refs/tags/{TAG}^{{commit}}").returncode != 0:
        print(f"check_plan_frozen: no {TAG} tag yet, so {PLAN} is not frozen")
        return 0

    root = Path(git("rev-parse", "--show-toplevel").stdout.strip())
    at_tag = git("show", f"{TAG}:{PLAN}")
    if at_tag.returncode != 0:
        print(f"check_plan_frozen: {PLAN} is missing at {TAG}")
        return 1
    current_path = root / PLAN
    current = current_path.read_text(encoding="utf-8") if current_path.exists() else ""

    before, after = frozen_part(at_tag.stdout), frozen_part(current)
    if before == after:
        print(f"check_plan_frozen: {PLAN} matches {TAG} above '{DEVIATIONS}'")
        return 0
    print(f"check_plan_frozen: {PLAN} changed above '{DEVIATIONS}' since {TAG}.")
    print("Only the Deviations section may change after the tag. Record the change there.\n")
    sys.stdout.writelines(difflib.unified_diff(before, after, f"{PLAN}@{TAG}", PLAN))
    return 1


if __name__ == "__main__":
    sys.exit(main())
