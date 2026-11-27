"""Seeded case order and question sets."""

import random
from collections.abc import Iterable

CASE_ORDER_SEED = 20261126
"""PLAN.md: the order cases are taken in."""


def case_order(case_ids: Iterable[str]) -> list[str]:
    """PLAN.md's case order: the ids sorted as strings, then shuffled with the case-order seed.

    Pass all 48 case ids. A run sized to n cases takes the first n of the result.
    """
    ordered = sorted(case_ids)
    random.Random(CASE_ORDER_SEED).shuffle(ordered)
    return ordered
