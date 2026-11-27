"""The search module: tokenising, chunking, ranking, snippets and their caps."""

import ast
import random
import sys
import time
from pathlib import Path

import pytest

from backread import search
from backread.search import ELLIPSIS, Index, split_into_chunks, tokenize

SEARCH_SOURCE = Path(search.__file__)

FILLER = (
    "We went over the plan again and agreed to keep the current approach for now. "
    "Someone raised a question about the timeline, and the team said it would follow up later. "
)


def ids(results: list[search.Snippet]) -> list[str]:
    return [snippet.record_id for snippet in results]


def test_imports_only_the_standard_library() -> None:
    tree = ast.parse(SEARCH_SOURCE.read_text())
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0 and node.module, "relative imports are not allowed"
            imported.add(node.module.split(".")[0])
    assert imported, "expected at least one import"
    assert imported <= sys.stdlib_module_names, imported - sys.stdlib_module_names


@pytest.mark.parametrize(
    ("text", "whole"),
    [
        ("Deploy v2.4.0 tonight.", "v2.4.0"),
        ("See INC-4412 for details", "inc-4412"),
        ("The budget is $12,500.", "$12500"),
        ("Starts on 2026-03-01, not before", "2026-03-01"),
        ("Edit src/app.py first", "src/app.py"),
        ("Mail ops@example.com", "ops@example.com"),
        ("Raised $4.5M last year", "$4.5m"),
        ("The team\u2019s plan", "team\u2019s"),
    ],
)
def test_tokenizer_keeps_identifiers_whole(text: str, whole: str) -> None:
    assert whole in tokenize(text)


def test_tokenizer_also_indexes_parts_of_compound_tokens() -> None:
    tokens = tokenize("auth-service INC-4412 $12,500")
    assert {"auth-service", "auth", "service", "inc-4412", "inc", "4412", "12500"} <= set(tokens)


@pytest.mark.parametrize(
    ("text", "inner"),
    [
        ("Deadline 2026-03-01T17:00Z sharp", "2026-03-01"),
        ("INC-4412's owner", "inc-4412"),
        ("The team\u2019s plan", "team"),
        ("Edit src/app.py first", "app.py"),
        ("Ship v2.4.0-rc1 today", "v2.4.0"),
        ("Mail ops@example.com", "example.com"),
    ],
)
def test_tokenizer_indexes_identifiers_inside_longer_tokens(text: str, inner: str) -> None:
    assert inner in tokenize(text)


def test_tokenizer_keeps_words_that_are_meaningful_in_uppercase() -> None:
    assert tokenize("US budget, IT team, Will said") == [
        "us",
        "budget",
        "it",
        "team",
        "will",
        "said",
    ]


def test_tokenizer_drops_stopwords_and_punctuation() -> None:
    assert tokenize("What is the owner of this?") == ["owner"]
    assert tokenize(" ... !!! ") == []


def test_short_records_are_one_chunk() -> None:
    assert split_into_chunks("  hello there  ") == [(2, "hello there")]
    assert split_into_chunks("   ") == []


def test_long_records_are_chunked_at_about_800_characters() -> None:
    text = FILLER * 40
    pieces = split_into_chunks(text)
    assert len(pieces) > 1
    assert all(400 <= len(piece) <= 800 for _, piece in pieces[:-1])
    # Every piece is the text at its offset, and together they cover every word.
    assert all(text[offset : offset + len(piece)] == piece for offset, piece in pieces)
    assert " ".join(piece for _, piece in pieces).split() == text.split()


def test_chunks_break_at_whitespace_when_they_can() -> None:
    pieces = split_into_chunks(FILLER * 40)
    assert all(piece.endswith(".") for _, piece in pieces)


def test_a_record_without_whitespace_is_cut_hard() -> None:
    pieces = split_into_chunks("x" * 2000)
    assert [len(piece) for _, piece in pieces] == [800, 800, 400]


def test_handles_resolve_to_their_chunks() -> None:
    long_text = FILLER * 20 + "The deploy key rotates on Fridays."
    index = Index([("t1", "short turn"), ("t2", long_text)])
    [hit] = index.search("deploy key rotates", k=1)
    chunk = index.chunk(hit.handle)
    assert chunk.record_id == "t2" == hit.record_id
    assert hit.handle.startswith("t2#") and hit.handle != "t2#0"
    assert long_text[chunk.start : chunk.start + len(chunk.text)] == chunk.text
    with pytest.raises(KeyError):
        index.chunk("t1#9")


def test_duplicate_record_ids_are_rejected() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        Index([("t1", "a"), ("t1", "b")])


def test_ranking_prefers_rarer_and_more_frequent_terms() -> None:
    index = Index(
        [
            ("weather", "The weather was fine and the meeting ran long."),
            ("db", "The database migration failed. We rolled the database migration back."),
            ("once", "A database came up once in passing during the meeting."),
            ("other", "Lunch was at noon and the meeting ran long."),
        ]
    )
    assert ids(index.search("database migration")) == ["db", "once"]


def test_ranking_prefers_shorter_chunks_with_the_same_matches() -> None:
    index = Index(
        [
            ("long", "The rollback owner is Priya. " + FILLER * 3),
            ("short", "The rollback owner is Priya."),
        ]
    )
    assert ids(index.search("rollback owner")) == ["short", "long"]


@pytest.mark.parametrize(
    ("query", "wanted", "decoy"),
    [
        ("INC-4412", "INC-4412", "INC-4413"),
        ("v2.4.0", "v2.4.0", "v2.4.1"),
        ("$12,500", "$12,500", "$12,000"),
        ("2026-03-01", "2026-03-01", "2026-03-02"),
        ("2026-03-01", "2026-03-01T17:00Z", "2026-03-02T17:00Z"),
        ("INC-4412", "INC-4412's", "INC-4413's"),
        ("app.py", "src/app.py", "src/app_py.txt"),
        ("v2.4.0", "v2.4.0-rc1", "v2.4.1-rc1"),
    ],
)
def test_identifiers_match_exactly_over_near_misses(query: str, wanted: str, decoy: str) -> None:
    index = Index(
        [
            ("decoy", f"Logged {decoy} against the release."),
            ("filler", FILLER),
            ("wanted", f"Logged {wanted} against the release."),
        ]
    )
    assert ids(index.search(query))[0] == "wanted"


def test_a_part_of_an_identifier_still_finds_it() -> None:
    index = Index([("a", "Tracked as INC-4412."), ("b", FILLER)])
    assert ids(index.search("incident 4412")) == ["a"]


def test_snippets_are_centred_on_the_matching_terms() -> None:
    text = FILLER * 2 + "The on-call owner for payments is Dana Okafor. " + FILLER * 2
    index = Index([("t1", text)], chunk_chars=2000)
    [hit] = index.search("payments owner", snippet_chars=200)
    assert len(hit.text) <= 200
    assert "The on-call owner for payments is Dana Okafor." in hit.text
    assert hit.text.startswith(ELLIPSIS) and hit.text.endswith(ELLIPSIS)
    # Cut at word boundaries: no partial word next to either ellipsis.
    assert hit.text[1] != " " and hit.text[-2] != " "
    assert all(word in text for word in hit.text.strip(ELLIPSIS).split())


def test_snippets_cut_at_line_breaks_too() -> None:
    lines = [f"line{n:03d}" for n in range(300)]
    lines[150] = "target"
    text = "\n".join(lines)
    index = Index([("t1", text)], chunk_chars=len(text))
    [hit] = index.search("target", snippet_chars=60)
    assert "target" in hit.text
    assert all(word in lines for word in hit.text.strip(ELLIPSIS).split())


def test_a_short_chunk_is_its_own_snippet() -> None:
    index = Index([("t1", "Ship the hotfix on Friday.")])
    [hit] = index.search("hotfix")
    assert hit.text == "Ship the hotfix on Friday."


@pytest.mark.parametrize("snippet_chars", [20, 50, 120, 500])
def test_every_snippet_respects_the_per_snippet_cap(snippet_chars: int) -> None:
    records = [(f"t{i}", FILLER * 5 + f"marker {i} " + FILLER * 5) for i in range(5)]
    hits = Index(records).search("marker timeline", k=5, snippet_chars=snippet_chars)
    assert hits
    assert all(len(hit.text) <= snippet_chars for hit in hits)


@pytest.mark.parametrize("total_chars", [20, 100, 700, 1600])
def test_snippets_together_respect_the_total_cap(total_chars: int) -> None:
    records = [(f"t{i}", FILLER * 5 + f"marker {i} " + FILLER * 5) for i in range(5)]
    hits = Index(records).search("marker", k=5, snippet_chars=500, total_chars=total_chars)
    assert sum(len(hit.text) for hit in hits) <= total_chars
    assert len(hits) <= 5


def test_default_caps_return_three_snippets_within_1600_characters() -> None:
    records = [(f"t{i}", FILLER * 5 + f"marker {i} " + FILLER * 5) for i in range(5)]
    hits = Index(records).search("marker")
    assert len(hits) == 3
    assert all(len(hit.text) <= 500 for hit in hits)
    assert sum(len(hit.text) for hit in hits) <= 1600


@pytest.mark.parametrize("query", ["", "   ", "the of and", "?!"])
def test_an_empty_query_returns_nothing(query: str) -> None:
    assert Index([("t1", FILLER)]).search(query) == []


def test_an_empty_index_returns_nothing() -> None:
    index = Index([])
    assert len(index) == 0
    assert index.search("anything at all") == []
    assert Index([("t1", ""), ("t2", "  ")]).search("anything") == []


def test_no_match_returns_nothing() -> None:
    assert Index([("t1", FILLER)]).search("kubernetes") == []


def test_k_limits_the_number_of_results() -> None:
    records = [(f"t{i}", f"marker {i}") for i in range(10)]
    index = Index(records)
    assert len(index.search("marker", k=5)) == 5
    assert index.search("marker", k=0) == []


def test_ties_keep_record_order() -> None:
    index = Index([("b", "same words here"), ("a", "same words here")])
    assert ids(index.search("same words")) == ["b", "a"]


@pytest.mark.parametrize(
    "caps", [{"snippet_chars": 0}, {"snippet_chars": 19}, {"total_chars": 19}, {"k": -1}]
)
def test_invalid_caps_are_rejected(caps: dict[str, int]) -> None:
    with pytest.raises(ValueError):
        Index([]).search("x", **caps)


def test_a_snippet_too_small_for_the_remaining_total_is_left_out() -> None:
    records = [(f"t{i}", FILLER * 5 + f"marker {i} " + FILLER * 5) for i in range(3)]
    hits = Index(records).search("marker", snippet_chars=490, total_chars=500)
    assert len(hits) == 1


def make_conversation(tokens: int) -> list[tuple[str, str]]:
    """A synthetic conversation of about `tokens` tokens, at about 4 characters per token."""
    rng = random.Random(7)
    words = [
        *(
            "deploy rollback owner budget incident release migration schema payments "
            + "review timeline customer outage ticket staging cache retry queue alert"
        ).split(" "),
        *(f"INC-{n}" for n in range(4000, 4100)),
        *(f"v2.{n}.0" for n in range(30)),
        *(f"2026-03-{n:02d}" for n in range(1, 29)),
        *(f"${n},500" for n in range(1, 40)),
    ]
    records: list[tuple[str, str]] = []
    chars = 0
    while chars < tokens * 4:
        text = " ".join(rng.choice(words) for _ in range(rng.randint(20, 400))) + "."
        records.append((f"turn-{len(records)}", text))
        chars += len(text)
    return records


def test_indexes_a_64k_token_conversation_in_under_a_second() -> None:
    records = make_conversation(64_000)
    started = time.perf_counter()
    index = Index(records)
    elapsed = time.perf_counter() - started
    assert len(index) > 300
    assert elapsed < 1.0, f"indexing took {elapsed:.2f}s"
