"""The `backread` command, on the captured Claude Code fixtures and small made-up transcripts."""

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from backread import store
from backread.cli import GET_CHARS, main
from backread.transcript import NO_COMPACTION, Transcript

ROOT = Path(__file__).parents[1]
PROJECT = ROOT / "tests" / "fixtures" / "claude-code" / "2.1.327" / "projects" / "-work-scratch"
SESSION = "00000000-0000-4000-8000-000000000001"
MAIN = PROJECT / f"{SESSION}.jsonl"
AGENT = "a08def6cfa45fe315"
BOUNDARY_LINE = 71  # the `compact_boundary` record in MAIN


@pytest.fixture(autouse=True)
def cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Every test caches under its own folder, never the user's."""
    folder = tmp_path / "cache"
    monkeypatch.setenv("BACKREAD_CACHE_DIR", str(folder))
    return folder


@pytest.fixture
def session(tmp_path: Path) -> Path:
    """A copy of the captured session, main transcript and subagent folder, to edit."""
    shutil.copytree(PROJECT, tmp_path / "project")
    return tmp_path / "project" / f"{SESSION}.jsonl"


def run(capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str, str]:
    status = main(list(args))
    out, err = capsys.readouterr()
    return status, out, err


def user(text: str, number: int) -> str:
    record = {
        "type": "user",
        "uuid": f"u{number}",
        "timestamp": f"2026-01-01T00:{number:02d}:00Z",
        "message": {"role": "user", "content": text},
    }
    return json.dumps(record) + "\n"


BOUNDARY = json.dumps({"type": "system", "subtype": "compact_boundary", "uuid": "b"}) + "\n"


def made_up(tmp_path: Path, *texts: str) -> Path:
    """A transcript of user messages, one per line from L1, then a compaction boundary."""
    path = tmp_path / "made-up.jsonl"
    path.write_text("".join(user(text, n) for n, text in enumerate(texts, start=1)) + BOUNDARY)
    return path


def long_text(words: int, marker_at: int | None = None) -> str:
    """Numbered filler words, with the word `needle` at one position."""
    return " ".join("needle" if i == marker_at else f"filler{i % 50}word" for i in range(words))


# search


def test_search_finds_text_the_summary_dropped(capsys: pytest.CaptureFixture[str]) -> None:
    status, out, err = run(capsys, "search", "--transcript", str(MAIN), "Clementine", "starter")
    assert status == 0
    assert err == ""
    assert f"(project -work-scratch, session {SESSION})" in out
    assert "[L32] result from Read, 2026-11-27 02:02 UTC\n" in out
    assert "Starter name: Clementine." in out
    assert out.rstrip().endswith("`backread get <handle>` prints the whole record.")


def test_search_reaches_subagent_transcripts(capsys: pytest.CaptureFixture[str]) -> None:
    status, out, _ = run(capsys, "search", "--transcript", str(MAIN), "organic compound")
    assert status == 0
    assert f"[{AGENT}:L17] result from Grep, in subagent {AGENT}," in out


def test_search_marks_what_the_model_still_sees(capsys: pytest.CaptureFixture[str]) -> None:
    _, out, _ = run(capsys, "search", "--transcript", str(MAIN), "Genovese basil")
    assert (
        "[L63] assistant message, 2026-11-27 02:03 UTC, still in context after the summary" in out
    )


def test_search_prints_at_most_three_capped_snippets(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = made_up(tmp_path, *(f"needle {long_text(300)}" for _ in range(5)))
    status, out, _ = run(capsys, "search", "--transcript", str(path), "needle")
    assert status == 0
    blocks = out.split("\n\n")[1:-1]  # between the heading and the closing hint
    assert len(blocks) == 3
    for block in blocks:
        heading, snippet = block.split("\n", 1)
        assert heading.startswith("[L")
        assert len(snippet) <= 500


def test_a_match_deep_in_a_record_gets_a_chunk_handle(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = made_up(tmp_path, long_text(1000, marker_at=900))
    _, out, _ = run(capsys, "search", "--transcript", str(path), "needle")
    heading = out.split("\n\n")[1].split("\n")[0]
    assert heading.startswith("[L1#")
    assert heading != "[L1#0]"
    handle = heading[1 : heading.index("]")]
    status, record, _ = run(capsys, "get", "--transcript", str(path), handle)
    assert status == 0
    assert "needle" in record


def test_no_match_exits_1_and_says_what_to_try(capsys: pytest.CaptureFixture[str]) -> None:
    status, out, err = run(capsys, "search", "--transcript", str(MAIN), "zebra")
    assert status == 1
    assert err == ""
    assert out == (
        'No matches for "zebra" in the conversation before the last compaction (15 records '
        "searched). Try other words that would appear as written: names, numbers, file names, "
        "error text.\n"
    )


def test_a_query_of_only_common_words_exits_2(capsys: pytest.CaptureFixture[str]) -> None:
    status, out, err = run(capsys, "search", "--transcript", str(MAIN), "what", "is", "the")
    assert status == 2
    assert out == ""
    assert err.startswith('"what is the" has no words to search for')


def test_common_words_are_rejected_before_the_transcript_is_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status, _, _ = run(capsys, "search", "--transcript", str(tmp_path / "gone.jsonl"), "the")
    assert status == 2


# get


def test_get_prints_the_whole_record(capsys: pytest.CaptureFixture[str]) -> None:
    status, out, err = run(capsys, "get", "--transcript", str(MAIN), "L32")
    assert status == 0
    assert err == ""
    heading, text = out.split("\n", 1)
    assert heading == "[L32] result from Read, 2026-11-27 02:02 UTC"
    assert text.startswith("1\t# Sourdough notes\n")
    assert "Hydration that worked best: 72 percent." in text
    assert "Cut" not in text


def test_get_takes_a_subagent_handle(capsys: pytest.CaptureFixture[str]) -> None:
    status, out, _ = run(capsys, "get", "--transcript", str(MAIN), f"{AGENT}:L17")
    assert status == 0
    assert "Brake pads: rear pads are at about 30 percent" in out


def pages(path: Path, handle: str, capsys: pytest.CaptureFixture[str]) -> list[str]:
    """Every page `get` prints, following each "continues" handle from `handle`."""
    found: list[str] = []
    for _ in range(20):
        status, out, _ = run(capsys, "get", "--transcript", str(path), handle)
        assert status == 0
        body = out.split("\n", 1)[1]
        if "\n\n[Cut: " not in body:
            found.append(body.split("\n\n[Characters ")[0].removesuffix("\n"))
            return found
        page, note = body.split("\n\n[Cut: ")
        assert len(page) <= GET_CHARS
        found.append(page)
        handle = note.split("`backread get ")[1].split("`")[0]
    raise AssertionError("the continues handles never reached the end")


def test_get_cuts_a_long_record_and_says_how_to_continue(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = long_text(1500)
    path = made_up(tmp_path, text)
    _, out, _ = run(capsys, "get", "--transcript", str(path), "L1")
    note = out.split("\n\n[Cut: ")[1]
    assert note.startswith("characters 1 to ")
    assert f" of {len(text):,}. `backread get L1#" in note
    found = pages(path, "L1", capsys)
    assert len(found) > 2
    assert " ".join(found).split() == text.split()  # no gap and no overlap


def test_paging_crosses_a_long_run_of_whitespace(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = "hello world " * 5 + " " * 5000 + "needle tail"
    path = made_up(tmp_path, text)
    found = pages(path, "L1", capsys)
    assert " ".join(found).split() == text.split()


def test_trailing_whitespace_is_not_reported_as_cut(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = made_up(tmp_path, "word " * (GET_CHARS // 5) + " " * 100)
    _, out, _ = run(capsys, "get", "--transcript", str(path), "L1")
    assert "[Cut" not in out


@pytest.mark.parametrize("handle", ["L99", "L32#7", "L32.1", "nonsense", f"{AGENT}:L99"])
def test_an_unknown_handle_exits_2(capsys: pytest.CaptureFixture[str], handle: str) -> None:
    status, out, err = run(capsys, "get", "--transcript", str(MAIN), handle)
    assert status == 2
    assert out == ""
    assert err.startswith(f'No record "{handle}" in the conversation before the last compaction.')


# Nothing to search, and no transcript


@pytest.mark.parametrize("command", [["search", "bread"], ["get", "L4"]])
def test_no_compaction_exits_1_and_says_why(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: list[str]
) -> None:
    path = tmp_path / "early.jsonl"
    path.write_text("".join(MAIN.read_text().splitlines(keepends=True)[: BOUNDARY_LINE - 1]))
    status, out, _ = run(capsys, *command, "--transcript", str(path))
    assert status == 1
    assert out == NO_COMPACTION + "\n"


def test_an_unreadable_transcript_exits_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status, out, err = run(capsys, "search", "--transcript", str(tmp_path / "gone.jsonl"), "x")
    assert status == 2
    assert out == ""
    assert err.startswith("Could not read the transcript:")


def test_a_star_in_the_transcript_path_is_expanded(
    session: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The hook writes the project folder as `*` when the whole path is too long.
    pattern = session.parent.parent / "*" / session.name
    status, out, _ = run(capsys, "search", "--transcript", str(pattern), "brake", "pads")
    assert status == 0
    assert f"session {SESSION})" in out


@pytest.mark.parametrize(("copies", "found"), [(0, "no file"), (2, "2 files")])
def test_a_star_must_match_one_transcript(
    tmp_path: Path, copies: int, found: str, capsys: pytest.CaptureFixture[str]
) -> None:
    for number in range(copies):
        (tmp_path / f"p{number}").mkdir()
        shutil.copy(MAIN, tmp_path / f"p{number}" / MAIN.name)
    pattern = str(tmp_path / "*" / MAIN.name)
    status, out, err = run(capsys, "get", "--transcript", pattern, "L4")
    assert status == 2
    assert out == ""
    assert err == f"--transcript {pattern} matches {found}; it must match exactly one transcript.\n"


def test_bad_arguments_exit_2(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        main(["search"])
    assert raised.value.code == 2
    assert "exit status" not in capsys.readouterr().out


# Finding the transcript


def test_project_folders_are_named_like_claude_codes() -> None:
    assert store.project_folder(Path("/work/scratch")).name == "-work-scratch"
    assert store.project_folder(Path("/a/.claude/b_c")).name == "-a--claude-b-c"


# Folder names Claude Code 2.1.327 created for these working directories. Past 200 characters it
# cuts the name and adds a hash of the full path; an emoji is two UTF-16 code units, so two dashes.
LONG_DIRECTORY = (
    "/private/tmp/backread-long-path/"
    + "/".join(f"long-folder-{i}-abcdefghijklmnopqrstuvwxyz" for i in range(6))
    + "/caf\u00e9-\U0001f600"
)
LONG_FOLDER = (
    "-private-tmp-backread-long-path-"
    + "-".join(f"long-folder-{i}-abcdefghijklmnopqrstuvwxyz" for i in range(4))
    + "-long-bfjwqy"
)


@pytest.mark.parametrize(
    ("directory", "folder"),
    [
        (LONG_DIRECTORY, LONG_FOLDER),
        (
            "/private/tmp/backread-long-path/e\U0001f600x",
            "-private-tmp-backread-long-path-e--x",
        ),
    ],
)
def test_long_and_non_ascii_folder_names_match_claude_codes(directory: str, folder: str) -> None:
    assert store.project_folder(Path(directory)).name == folder


def test_a_folder_name_of_exactly_200_characters_is_not_cut() -> None:
    assert store.folder_name("/" + "a" * 199) == "-" + "a" * 199
    assert store.folder_name("/" + "a" * 200).startswith("-" + "a" * 199 + "-")


def test_a_path_that_is_not_utf8_is_read_as_node_reads_it() -> None:
    # Python keeps an undecodable byte as a lone surrogate; Node reads it as U+FFFD, one dash.
    assert store.folder_name("/tmp/caf\udce9") == "-tmp-caf-"


def test_a_long_paths_folder_with_another_hash_is_found_by_its_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    work = tmp_path.joinpath(*(f"long-folder-{i}-abcdefghijklmnopqrstuvwxyz" for i in range(6)))
    work.mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.chdir(work)
    exact = store.project_folder(Path.cwd())
    assert len(exact.name) > store.MAX_FOLDER_NAME
    prefix = exact.name[: store.MAX_FOLDER_NAME]

    def session(folder: str, cwd: Path, text: str) -> None:
        (exact.parent / folder).mkdir(parents=True)
        record = json.loads(user(text, 1)) | {"cwd": str(cwd)}
        (exact.parent / folder / f"{SESSION}.jsonl").write_text(
            json.dumps(record) + "\n" + BOUNDARY
        )

    session(f"{prefix}-other", work.parent / "elsewhere-with-the-same-start", "zucchini")
    status, _, err = run(capsys, "search", "zucchini")
    assert status == 2  # same first 200 characters, another directory
    assert err.startswith("No Claude Code transcript found")

    session(f"{prefix}-oldhash", work, "zucchini bread")
    status, out, _ = run(capsys, "search", "zucchini")
    assert status == 0
    assert f"(project {prefix}-oldhash, session {SESSION})" in out


def test_the_newest_transcript_for_the_folder_is_searched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    work = tmp_path / "work"
    (work / "sub" / "dir").mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.chdir(work)
    folder = store.project_folder(Path.cwd())
    folder.mkdir(parents=True)
    old = folder / "00000000-0000-4000-8000-00000000000a.jsonl"
    old.write_text(user("old session about zucchini", 1) + BOUNDARY)
    os.utime(old, (1, 1))
    shutil.copy(MAIN, folder / f"{SESSION}.jsonl")
    shutil.copytree(PROJECT / SESSION, folder / SESSION)

    monkeypatch.chdir(work / "sub" / "dir")  # a parent folder's sessions are found too
    status, out, _ = run(capsys, "search", "brake", "pads")
    assert status == 0
    assert f"(project {folder.name}, session {SESSION})" in out
    assert f"[{AGENT}:L17]" in out


def test_no_transcript_for_the_folder_exits_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.chdir(tmp_path)
    status, out, err = run(capsys, "get", "L4")
    assert status == 2
    assert out == ""
    assert err.startswith("No Claude Code transcript found for ")
    assert "--transcript" in err


# The cache


def test_a_second_run_reads_the_cache(
    session: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(capsys, "search", "--transcript", str(session), "Clementine")[0] == 0

    def no_parsing(path: Path | str) -> Transcript:
        raise AssertionError("parsed again")

    monkeypatch.setattr(store, "read", no_parsing)
    with session.open("a") as file:  # the session goes on after the compaction
        file.write(user("a later turn about zucchini", 99))
    status, out, _ = run(capsys, "get", "--transcript", str(session), "L32")
    assert status == 0
    assert "Clementine" in out


def test_a_new_compaction_rebuilds_the_cache(
    session: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(capsys, "search", "--transcript", str(session), "zucchini")[0] == 1
    with session.open("a") as file:
        file.write(user("a later turn about zucchini", 99) + BOUNDARY)
    status, out, _ = run(capsys, "search", "--transcript", str(session), "zucchini")
    assert status == 0
    assert "a later turn about zucchini" in out


def test_a_broken_cache_file_is_rebuilt(
    session: Path, cache: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run(capsys, "search", "--transcript", str(session), "Clementine")
    [file] = cache.iterdir()
    file.write_bytes(b"not a pickle")
    status, out, _ = run(capsys, "search", "--transcript", str(session), "Clementine")
    assert status == 0
    assert "[L32]" in out
    assert file.read_bytes() != b"not a pickle"


def test_the_cache_is_private_to_the_user(
    session: Path, cache: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run(capsys, "search", "--transcript", str(session), "Clementine")
    assert stat.S_IMODE(cache.stat().st_mode) == 0o700
    assert [stat.S_IMODE(f.stat().st_mode) for f in cache.iterdir()] == [0o600]


def test_an_unwritable_cache_is_not_an_error(
    session: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    blocked = tmp_path / "a-file"
    blocked.write_text("")
    monkeypatch.setenv("BACKREAD_CACHE_DIR", str(blocked / "cache"))
    status, out, _ = run(capsys, "search", "--transcript", str(session), "Clementine")
    assert status == 0
    assert "[L32]" in out


def test_a_cache_folder_others_can_write_to_is_not_used(
    session: Path, cache: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cache.mkdir()
    cache.chmod(0o777)
    status, _, _ = run(capsys, "search", "--transcript", str(session), "Clementine")
    assert status == 0
    assert list(cache.iterdir()) == []


def cache_files(folder: Path, *names_and_mtimes: tuple[str, float]) -> list[Path]:
    """Cache files named as backread names them, from a short label, with the given mtimes."""
    paths: list[Path] = []
    for name, mtime in names_and_mtimes:
        path = folder / f"{name.encode().hex():0<32}.pickle"
        path.write_bytes(b"x" * 10)
        os.utime(path, (mtime, mtime))
        paths.append(path)
    return paths


def test_eviction_keeps_the_most_recently_used_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store, "CACHE_MAX_FILES", 2)
    old, middle, new = cache_files(tmp_path, ("old", 1), ("middle", 2), ("new", 3))
    store.evict(tmp_path, keep=new)
    assert sorted(tmp_path.iterdir()) == sorted([middle, new])
    assert not old.exists()


def test_eviction_caps_the_total_size_but_keeps_the_file_just_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store, "CACHE_MAX_BYTES", 15)
    older, newer, written = cache_files(tmp_path, ("older", 1), ("newer", 2), ("written", 0))
    store.evict(tmp_path, keep=written)
    assert list(tmp_path.iterdir()) == [written]
    monkeypatch.setattr(store, "CACHE_MAX_BYTES", 5)  # even when it alone is over the cap
    store.evict(tmp_path, keep=written)
    assert list(tmp_path.iterdir()) == [written]
    assert not older.exists() and not newer.exists()


def test_eviction_leaves_other_files_alone_but_clears_stale_partial_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store, "CACHE_MAX_FILES", 1)
    old, new = cache_files(tmp_path, ("old", 1), ("new", 2))
    foreign = tmp_path / "another-tool.pickle"
    foreign.write_bytes(b"theirs")
    os.utime(foreign, (0, 0))
    stale, fresh = tmp_path / "tmpabc123.tmp", tmp_path / "tmpdef456.tmp"
    stale.write_bytes(b"partial")
    fresh.write_bytes(b"partial")
    os.utime(stale, (0, 0))
    store.evict(tmp_path, keep=new)
    assert sorted(tmp_path.iterdir()) == sorted([foreign, fresh, new])
    assert not old.exists() and not stale.exists()


def test_a_cache_hit_counts_as_a_use(
    session: Path,
    cache: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(store, "CACHE_MAX_FILES", 2)
    sessions: list[Path] = []
    for name in ("a", "b", "c"):
        copy = tmp_path / name / session.name
        shutil.copytree(session.parent, copy.parent)
        sessions.append(copy)
    a, b, c = sessions

    def cached(transcript: Path) -> Path:
        name = hashlib.sha256(str(transcript.resolve()).encode()).hexdigest()[:32]
        return cache / f"{name}.pickle"

    def search(transcript: Path) -> None:
        assert run(capsys, "search", "--transcript", str(transcript), "Clementine")[0] == 0

    file_a, file_b = cached(a), cached(b)
    search(a)
    search(b)
    os.utime(file_a, (1_000, 1_000))  # a older than b, whatever the clock's resolution
    os.utime(file_b, (2_000, 2_000))
    search(a)  # a cache hit refreshes a, so b is now the least recently used
    search(c)
    assert file_a.exists() and not file_b.exists()


def test_the_cache_folder_follows_xdg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BACKREAD_CACHE_DIR")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    assert store.cache_dir() == tmp_path / "backread"


# Running it


def test_the_command_is_installed_as_backread() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert project["scripts"] == {"backread": "backread.cli:main"}


def test_python_m_backread_runs_it(cache: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "backread", "get", "--transcript", str(MAIN), "L4"],
        capture_output=True,
        text=True,
        env={**os.environ, "BACKREAD_CACHE_DIR": str(cache)},
        check=False,
    )
    assert result.returncode == 0
    assert result.stdout.startswith("[L4] user message, ")
