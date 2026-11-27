"""PLAN.md's case order."""

import random

from backread_exp.sample import CASE_ORDER_SEED, case_order


def test_case_order_sorts_then_shuffles_with_the_plan_seed() -> None:
    ids = ["c-b", "c-a", "c-d", "c-c"]
    expected = sorted(ids)
    random.Random(20261126).shuffle(expected)
    assert CASE_ORDER_SEED == 20261126
    assert case_order(ids) == expected
    assert case_order(reversed(ids)) == expected
