"""The practice suite loads offline, has the published shape, and never exposes turn tags.

Integration tests: loading needs tiktoken's `cl100k_base` file, which is downloaded on first use,
so these run under `make verify`, never under `make ready`.
"""

import hashlib
import socket
from collections.abc import Iterator

import pytest
from compactbench.tokens import count_tokens

from backread_exp.dataset import Case, Turn, load_practice

pytestmark = pytest.mark.integration

# sha256 over every turn and question of practice@2.0.1. If this changes, the cases changed:
# re-check docs/dataset-notes.md and everything sized from it before updating the digest.
SUITE_DIGEST = "e8b4e83f4758eac738398e575a3e5835ab551fa32cdc78e08dd63cf516e7cc28"


@pytest.fixture(scope="module")
def cases() -> Iterator[tuple[Case, ...]]:
    """Loads the suite with every new network connection refused, after the first fetch.

    CompactBench sizes each generated conversation with the `cl100k_base` tokenizer, whose file
    tiktoken downloads on first use. Counting once beforehand is that first fetch.
    """
    count_tokens("fetch the tokenizer file")

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("loading the dataset opened a network connection")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(socket, "socket", refuse)
        patch.setattr(socket, "create_connection", refuse)
        load_practice.cache_clear()
        yield load_practice()


def all_turns(cases: tuple[Case, ...]) -> Iterator[Turn]:
    return (turn for case in cases for cycle in case.cycles for turn in cycle.turns)


def test_suite_shape(cases: tuple[Case, ...]) -> None:
    assert len(cases) == 48
    assert all(len(case.cycles) == 5 for case in cases)
    assert sum(len(cycle.questions) for case in cases for cycle in case.cycles) == 4546


def test_no_turn_exposes_tags(cases: tuple[Case, ...]) -> None:
    turns = list(all_turns(cases))
    assert turns
    assert not any(hasattr(turn, "tags") for turn in turns)
    with pytest.raises(AttributeError):
        object.__setattr__(turns[0], "tags", ["embedded"])


def test_cycles_are_numbered_in_order(cases: tuple[Case, ...]) -> None:
    for case in cases:
        assert [cycle.index for cycle in case.cycles] == [0, 1, 2, 3, 4]


def test_turns_through_joins_cycles_in_order(cases: tuple[Case, ...]) -> None:
    case = cases[0]
    joined = case.turns_through(2)
    assert joined == case.cycles[0].turns + case.cycles[1].turns + case.cycles[2].turns
    assert [turn.id for turn in joined] == sorted(turn.id for turn in joined)
    for out_of_range in (-1, 5):
        with pytest.raises(IndexError):
            case.turns_through(out_of_range)


def test_suite_content_is_pinned(cases: tuple[Case, ...]) -> None:
    digest = hashlib.sha256()
    for case in cases:
        for cycle in case.cycles:
            for turn in cycle.turns:
                digest.update(
                    f"{case.case_id}|{cycle.index}|{turn.id}|{turn.role}|{turn.name}|"
                    f"{turn.content}\n".encode()
                )
            for question in cycle.questions:
                digest.update(question.model_dump_json().encode())
    assert digest.hexdigest() == SUITE_DIGEST
