"""Fail if `make report` changes a generated file: the tables, charts, gallery and REPORT.md's
generated blocks must match the saved runs. Run by `make verify`; needs no key.

It deletes the generated results, runs the report from the committed runs, then asks git which
generated files changed, appeared or went missing. Every file must come out byte for byte the
same, except PNGs: their pixels depend on the platform's rasteriser and zlib, so a PNG passes when
it has the same size and its pixels are within `PIXEL_TOLERANCE`, and the committed bytes are put
back so the tree stays clean. The SVG of each chart, which is checked byte for byte, already
proves the chart matches the summary.

Run from anywhere inside the repository: `uv run python scripts/check_report.py`.
"""

import io
import subprocess
import sys
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
GENERATED = (
    "REPORT.md",
    "results/summary.json",
    "results/tables.md",
    "results/charts",
    "results/gallery.md",
)
CHANNEL_STEP = 64
"""A pixel counts as different when a channel moved by more than this (of 255)."""
PIXEL_TOLERANCE = 0.002
"""The share of pixels that may differ before a PNG counts as changed."""


def git(*args: str) -> bytes:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True).stdout


def pixels(data: bytes) -> NDArray[np.int16]:
    with Image.open(io.BytesIO(data)) as image:
        return np.asarray(image.convert("RGBA"), dtype=np.int16)


def same_picture(path: str) -> bool:
    """Whether the regenerated PNG at `path` draws what the committed one does."""
    old, new = pixels(git("show", f":{path}")), pixels((ROOT / path).read_bytes())
    if old.shape != new.shape:
        print(f"  {path}: size {old.shape[1]}x{old.shape[0]} -> {new.shape[1]}x{new.shape[0]}")
        return False
    diff = np.abs(old - new).max(axis=2)
    share = float((diff > CHANNEL_STEP).mean())
    print(
        f"  {path}: {float((diff > 0).mean()):.3%} of pixels differ at all, {share:.3%} by more"
        f" than {CHANNEL_STEP}; largest step {int(diff.max())}"
    )
    return share <= PIXEL_TOLERANCE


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
    return 0


if __name__ == "__main__":
    sys.exit(main())
