"""BM25 keyword search over a list of records, with capped snippets. Standard library only.

Records are `(id, text)` pairs: conversation turns, tool results, anything with text. Long
records are split into chunks of about 800 characters, and each chunk is scored on its own.
A search returns snippets cut from the best chunks, centred on the query terms they contain,
each carrying its record id and a chunk handle that `Index.chunk` resolves.

This module knows nothing about the benchmark or Claude Code: the experiment and the
`backread` command both use it.
"""

import math
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

CHUNK_CHARS = 800
"""Records longer than this are split into chunks of at most this many characters."""

ELLIPSIS = "…"
"""Marks a snippet cut from the middle of its chunk. Counts toward the snippet's cap."""

MIN_SNIPPET_CHARS = 20
"""The smallest snippet worth returning. Smaller caps are rejected, and a snippet whose share
of the total cap would be smaller is left out."""

# BM25 parameters, at their usual values.
K1 = 1.5
B = 0.75

# A token is a number with thousands separators (`12,500`, `$12,500.00`), or a run of word
# characters joined by internal punctuation, so identifiers, versions, dates, paths and
# addresses stay whole: `INC-4412`, `v2.4.0`, `2026-03-01`, `src/app.py`, `ops@example.com`.
# Thousands separators are dropped and a leading `$` is kept, so `$12,500` is the term
# `$12500`, distinct from the plain number `12500` (which is still indexed as its part).
TOKEN = re.compile(r"\$?\d{1,3}(?:,\d{3})+(?:\.\d+)?|\$?\w+(?:[-./:@'\u2019]\w+)*")

# A trailing possessive, dropped so `INC-4412's` is also indexed as `INC-4412`.
POSSESSIVE = re.compile(r"['\u2019]s$")

# Where a joined token holds smaller identifiers: path, port and address separators, the `T`
# of an ISO timestamp, and a suffix after a version. `2026-03-01T17:00Z` is also indexed as
# `2026-03-01`, `src/app.py` as `app.py`, and `v2.4.0-rc1` as `v2.4.0`.
SEGMENT_BREAK = re.compile(r"[/:@]|(?<=\d)t(?=\d)|(?<=\d)-(?=[a-z])")

# A compound token is also indexed under its parts, so `auth service` still finds
# `auth-service`. Parts shorter than this are dropped as noise (the `4` and `0` of `v2.4.0`).
PART = re.compile(r"[^\W_]+")
MIN_PART_CHARS = 2

WHITESPACE = re.compile(r"\s")

# Common English function words. Words that are often meaningful in uppercase or as names
# (`IT`, `US`, `Will`) are left out, because matching is case-insensitive.
STOPWORDS = frozenset(
    """
    a an and are as at be but by did do does for from had has have he her his i if in is
    its me my no not of on or our she so than that the their them then there these they this
    to too was we were what when where which who why with would you your
    """.split()  # noqa: SIM905
)


def terms(token: str) -> list[str]:
    """The index terms for one token: the whole token, lowercased, then the smaller
    identifiers inside it, then its alphanumeric parts."""
    whole = token.lower().replace(",", "")
    if whole in STOPWORDS:
        return []
    base = POSSESSIVE.sub("", whole)
    segments = [s for s in SEGMENT_BREAK.split(base) if len(s) >= MIN_PART_CHARS]
    parts = [p for p in PART.findall(base) if len(p) >= MIN_PART_CHARS]
    found = dict.fromkeys([whole, base, *segments, *parts])
    return [whole, *(t for t in found if t and t != whole and t not in STOPWORDS)]


def tokenize(text: str) -> list[str]:
    """Every index term in `text`, in order, with repeats."""
    return [term for match in TOKEN.finditer(text) for term in terms(match.group())]


@dataclass(frozen=True)
class Chunk:
    """A piece of one record. `start` is its offset in the record's text."""

    handle: str
    record_id: str
    start: int
    text: str


@dataclass(frozen=True)
class Snippet:
    """Part of a chunk that matched a query, at most the snippet cap long."""

    handle: str
    record_id: str
    score: float
    text: str


def split_into_chunks(text: str, max_chars: int = CHUNK_CHARS) -> list[tuple[int, str]]:
    """Splits `text` into `(offset, piece)` pairs of at most `max_chars` characters.

    Each cut falls at the last paragraph break, line break, sentence end or space in the second
    half of the window, in that order of preference, or hard at `max_chars` if there is none.
    Whitespace between pieces is dropped. Blank text has no pieces.
    """
    pieces: list[tuple[int, str]] = []
    pos = 0
    while True:
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos >= len(text):
            return pieces
        end = pos + max_chars
        if end < len(text):
            window = text[pos:end]
            for separator in ("\n\n", "\n", ". ", " "):
                cut = window.rfind(separator, max_chars // 2)
                if cut != -1:
                    end = pos + cut + len(separator)
                    break
        pieces.append((pos, text[pos:end].rstrip()))
        pos = end


class Index:
    """A BM25 index over the chunks of a list of `(id, text)` records."""

    def __init__(self, records: Iterable[tuple[str, str]], chunk_chars: int = CHUNK_CHARS) -> None:
        self._chunks: list[Chunk] = []
        self._by_handle: dict[str, Chunk] = {}
        self._lengths: list[int] = []
        self._postings: dict[str, list[tuple[int, int]]] = {}
        seen: set[str] = set()
        for record_id, text in records:
            if record_id in seen:
                raise ValueError(f"duplicate record id: {record_id!r}")
            seen.add(record_id)
            for number, (start, piece) in enumerate(split_into_chunks(text, chunk_chars)):
                chunk = Chunk(f"{record_id}#{number}", record_id, start, piece)
                position = len(self._chunks)
                self._chunks.append(chunk)
                self._by_handle[chunk.handle] = chunk
                counts = Counter(tokenize(piece))
                self._lengths.append(sum(counts.values()))
                for term, count in counts.items():
                    self._postings.setdefault(term, []).append((position, count))
        total = sum(self._lengths)
        self._mean_length = total / len(self._lengths) if self._lengths else 0.0

    def __len__(self) -> int:
        """The number of chunks."""
        return len(self._chunks)

    def chunk(self, handle: str) -> Chunk:
        """The chunk a snippet's handle points to. Raises `KeyError` for an unknown handle.

        The index keeps chunks, not whole records: a caller that shows a full record keeps its
        own records and looks one up by `chunk.record_id`.
        """
        return self._by_handle[handle]

    def idf(self, term: str) -> float:
        """BM25 inverse document frequency of `term` across chunks. Never negative."""
        found = len(self._postings.get(term, ()))
        return math.log(1 + (len(self._chunks) - found + 0.5) / (found + 0.5))

    def search(
        self, query: str, k: int = 3, snippet_chars: int = 500, total_chars: int = 1600
    ) -> list[Snippet]:
        """The best `k` chunks for `query`, best first, as snippets.

        Each snippet is at most `snippet_chars` characters and all of them together at most
        `total_chars`; when the total runs short, the last snippets are cut shorter or left
        out. An empty query, a query of only stopwords, or an empty index returns no snippets.
        """
        if k < 0 or min(snippet_chars, total_chars) < MIN_SNIPPET_CHARS:
            raise ValueError(f"k must be at least 0 and both caps at least {MIN_SNIPPET_CHARS}")
        weights = {term: self.idf(term) for term in dict.fromkeys(tokenize(query))}
        scores: dict[int, float] = {}
        for term, weight in weights.items():
            for position, count in self._postings.get(term, ()):
                length = self._lengths[position] / self._mean_length
                saturation = count * (K1 + 1) / (count + K1 * (1 - B + B * length))
                scores[position] = scores.get(position, 0.0) + weight * saturation
        ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))[:k]

        snippets: list[Snippet] = []
        remaining = total_chars
        for position, score in ranked:
            budget = min(snippet_chars, remaining)
            if budget < MIN_SNIPPET_CHARS:
                break
            chunk = self._chunks[position]
            text = cut_snippet(chunk.text, weights, budget)
            snippets.append(Snippet(chunk.handle, chunk.record_id, score, text))
            remaining -= len(text)
        return snippets


def cut_snippet(text: str, weights: dict[str, float], budget: int) -> str:
    """The part of `text`, at most `budget` characters, that best covers the weighted terms.

    Picks the window holding the greatest total weight of distinct query terms, then centres
    it on the matched terms and trims it to word boundaries. An ellipsis marks each cut end.
    """
    if len(text) <= budget:
        return text
    inner = budget - 2 * len(ELLIPSIS)
    matches = [
        (m.start(), m.end(), found)
        for m in TOKEN.finditer(text)
        if (found := frozenset(terms(m.group())) & weights.keys())
    ]
    lo, hi = 0, 0
    best = -1.0
    for i, (start, _, _) in enumerate(matches):
        covered: set[str] = set()
        end = start
        for _, other_end, found in matches[i:]:
            if other_end - start > inner:
                break
            covered |= found
            end = other_end
        weight = sum(weights[term] for term in covered)
        if weight > best:
            best, lo, hi = weight, start, max(end, start)
    hi = min(max(hi, lo), lo + inner)

    slack = inner - (hi - lo)
    start = max(0, lo - slack // 2)
    end = min(len(text), start + inner)
    start = max(0, end - inner)
    # Trim partial words at each cut end, but never into the matched span.
    if start > 0:
        space = WHITESPACE.search(text, start, lo)
        start = space.end() if space else start
    if end < len(text):
        space = next((i for i in range(end - 1, hi - 1, -1) if text[i].isspace()), None)
        end = space if space is not None else end
    body = text[start:end].strip()
    return (ELLIPSIS if start > 0 else "") + body + (ELLIPSIS if end < len(text) else "")
