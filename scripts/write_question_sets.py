"""Writes data/question-sets.csv: the seeded case order and both question sets, from PLAN.md.

    uv run python scripts/write_question_sets.py

Running it again gives a byte-identical file; a test checks the committed file against it.
"""

from backread_exp.dataset import load_practice
from backread_exp.sample import MANIFEST, manifest_text


def main() -> None:
    MANIFEST.write_text(manifest_text(load_practice()), encoding="utf-8", newline="")
    print(f"wrote {MANIFEST}")


if __name__ == "__main__":
    main()
