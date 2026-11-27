"""Mechanical answer scoring. No judge model.

A thin wrapper over CompactBench's own scorer, so every score in this project is the benchmark's
score: `score` is CompactBench's `score_probe` and `counted` is its `counted`. The version is
pinned exactly in pyproject.toml, and importing this module fails if a different version is
installed, because a scorer change would silently change every number. See docs/scoring-notes.md.
"""

from importlib.metadata import version

from compactbench.contracts import (
    NOT_STATED,
    Probe,
    ProbeCategory,
    ProbeFormat,
    ProbeResult,
    ValueKind,
)
from compactbench.scoring import counted, score_probe

__all__ = [
    "COMPACTBENCH_VERSION",
    "NOT_STATED",
    "Probe",
    "ProbeCategory",
    "ProbeFormat",
    "ProbeResult",
    "ValueKind",
    "counted",
    "score",
]

COMPACTBENCH_VERSION = "0.3.0"
"""The CompactBench release whose scorer this project uses. Keep in step with pyproject.toml."""

_installed = version("compactbench")
if _installed != COMPACTBENCH_VERSION:
    raise ImportError(
        f"backread_exp.scoring is pinned to compactbench {COMPACTBENCH_VERSION}, "
        f"but {_installed} is installed; run `uv sync`"
    )


def score(probe: Probe, raw: object) -> ProbeResult:
    """Score one reader answer to one question.

    `raw` is the answer as the reader gave it, after JSON decoding: an option letter or text for
    `single`, a list of letters for `multi`, one string for `value`, a list of strings for `list`.
    Anything without a usable shape (None, a dict, a list of objects) scores 0 with
    `answered=False`. The result records whether the answer was stale, a trap or an abstention.
    """
    return score_probe(probe, raw)


def schema_key(fmt: ProbeFormat) -> str:
    """The answer schema a question of this format is sent (CompactBench's `answer_schema`), named.

    The API caches the answer schema as part of the prompt, ahead of the messages, so questions
    share a cached prefix only when they share a schema: a string for a choose-one question or a
    single value, a list of strings otherwise.
    """
    return "string" if fmt in (ProbeFormat.SINGLE, ProbeFormat.VALUE) else "list"
