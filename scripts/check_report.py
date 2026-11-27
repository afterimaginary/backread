"""Fail if `make report` changes a generated file: the tables, charts, gallery and REPORT.md's
generated blocks must match the saved runs. Run by `make verify`; needs no key.

It deletes the generated results, runs the report from the committed runs, then asks git which
generated files changed, appeared or went missing. Every file must come out byte for byte the
same, except PNGs, whose compressed bytes differ between platforms (macOS and Linux encode the
same pixels differently): a PNG passes when every pixel matches, and the committed bytes are put
back so the tree stays clean. Then it checks that README.md, which restates the headline numbers
in its own prose, still says what the summary and the spend ledger say (`backread_exp.readme`).

Run from anywhere inside the repository: `uv run python scripts/check_report.py`.
"""

import io
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from backread_exp import gallery, readme
from backread_exp.cost import Ledger
from backread_exp.report import LEDGER

ROOT = Path(__file__).resolve().parent.parent
GENERATED = (
    "REPORT.md",
    "results/summary.json",
    "results/tables.md",
    "results/charts",
    "results/gallery.md",
)


def git(*args: str) -> bytes:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True).stdout


def pixels(data: bytes) -> NDArray[np.uint8]:
    with Image.open(io.BytesIO(data)) as image:
        return np.asarray(image.convert("RGBA"), dtype=np.uint8)


def same_picture(path: str) -> bool:
    """Whether the regenerated PNG at `path` draws what the committed one does."""
    old, new = pixels(git("show", f":{path}")), pixels((ROOT / path).read_bytes())
    return old.shape == new.shape and bool((old == new).all())


def main() -> int:
    # From scratch, as the issue's acceptance test asks: nothing may depend on an earlier copy.
    for name in ("summary.json", "tables.md", "gallery.md"):
        (ROOT / "results" / name).unlink(missing_ok=True)
    for chart in (ROOT / "results" / "charts").glob("*"):
        chart.unlink()
    subprocess.run([sys.executable, "-m", "backread_exp", "report"], cwd=ROOT, check=True)
    status = git("status", "--porcelain", "--untracked-files=all", "--", *GENERATED).decode()
    changed: list[str] = []
    for line in status.splitlines():
        code, path = line[:2], line[3:]
        if code == " M" and path.endswith(".png") and same_picture(path):
            (ROOT / path).write_bytes(git("show", f":{path}"))
        else:
            changed.append(line)
    if changed:
        print("check_report: make report changed generated files; commit them:", file=sys.stderr)
        print("\n".join(changed), file=sys.stderr)
        return 1
    print("check_report: the generated files match the saved runs")
    summary = json.loads((ROOT / "results" / "summary.json").read_text(encoding="utf-8"))
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    picks = len(gallery.read_picks(ROOT / "results" / gallery.PICKS))
    if stale := readme.problems(text, summary, Ledger(LEDGER).entries(), picks):
        print(
            "check_report: README.md disagrees with the summary, ledger or gallery picks:",
            file=sys.stderr,
        )
        print("\n".join(f"- README.md {problem}" for problem in stale), file=sys.stderr)
        return 1
    print("check_report: README.md's numbers match the summary and the ledger")
    return 0


if __name__ == "__main__":
    sys.exit(main())
