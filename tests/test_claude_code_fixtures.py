"""Checks the captured Claude Code transcripts: nothing personal in them, versions recorded.

Fixtures are public, so any file under `tests/fixtures/` whose contents or path hold a home path
(plain, or encoded the way Claude Code names project folders), an email address or a hostname
fails here. Each Claude Code fixture folder is named for the version that wrote it,
and `docs/transcript-format.md` names that version.
"""

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
CLAUDE_CODE = FIXTURES / "claude-code"
FORMAT_DOC = ROOT / "docs" / "transcript-format.md"
VERSION = re.compile(r"^\d+\.\d+\.\d+$")

# Kept apart from the scrubber's own patterns on purpose, so a mistake in one doesn't hide in both.
LEAKS = {
    "a home path": re.compile(r"/Users/|/home/|-Users-|-home-"),
    "an email address": re.compile(r"[\w.%+-]+@[\w-]+(\.[\w-]+)*\.[A-Za-z]{2,}"),
    "a hostname": re.compile(
        r"\b[A-Za-z0-9-]+\.(local|lan|localdomain|internal|home\.arpa)\b(?![.\w-])"
        r"|\b(MacBook|iMac|Mac-mini|Mac-Studio|DESKTOP-|LAPTOP-)[A-Za-z0-9-]*",
        re.IGNORECASE,
    ),
}

sys.path.insert(0, str(ROOT))
from scripts import scrub_transcript  # noqa: E402


def fixture_files() -> list[Path]:
    return sorted(path for path in FIXTURES.rglob("*") if path.is_file())


def version_folders() -> list[Path]:
    return sorted(path for path in CLAUDE_CODE.iterdir() if path.is_dir())


def test_there_are_claude_code_fixtures() -> None:
    folders = version_folders()
    assert folders, "no captured Claude Code transcripts"
    for folder in folders:
        assert list(folder.rglob("*.jsonl")), f"{folder.name} holds no transcript"


@pytest.mark.parametrize("leak", LEAKS)
def test_no_fixture_leaks(leak: str) -> None:
    pattern = LEAKS[leak]
    hits = [
        f"{path.relative_to(ROOT)}:{number}: {match.group(0)}"
        for path in fixture_files()
        for number, line in enumerate(path.read_text(errors="replace").splitlines(), start=1)
        for match in pattern.finditer(line)
    ]
    hits += [
        f"{path.relative_to(ROOT)}: {match.group(0)}"
        for path in fixture_files()
        for match in pattern.finditer(path.relative_to(FIXTURES).as_posix())
    ]
    assert hits == [], f"{leak} found at {', '.join(hits)}"


@pytest.mark.parametrize(
    ("leak", "text"),
    [
        ("a home path", '"cwd": "/Users/someone/project"'),
        ("a home path", "/home/someone/.claude/projects"),
        ("a home path", "projects/-Users-someone-src-app/0a1b.jsonl"),
        ("an email address", "write to someone@example.com"),
        ("a hostname", "ssh build-box.local"),
        ("a hostname", "Someones-MacBook-Pro"),
        ("a hostname", "DESKTOP-AB12CD"),
    ],
)
def test_each_leak_pattern_catches_its_own_samples(leak: str, text: str) -> None:
    assert LEAKS[leak].search(text)


@pytest.mark.parametrize(
    "text", ['"cwd": "/work/scratch"', "~/.claude/projects", "[email]", "settings.local.json"]
)
def test_leak_patterns_pass_scrubbed_text(text: str) -> None:
    assert not any(pattern.search(text) for pattern in LEAKS.values())


def test_folders_are_named_for_the_version_that_wrote_them() -> None:
    for folder in version_folders():
        assert VERSION.match(folder.name), f"{folder.name} is not a version number"
        versions = {
            record["version"]
            for path in folder.rglob("*.jsonl")
            for line in path.read_text().splitlines()
            if "version" in (record := json.loads(line))
        }
        assert versions == {folder.name}


def test_the_format_doc_names_each_version() -> None:
    doc = FORMAT_DOC.read_text()
    for folder in version_folders():
        assert f"Claude Code {folder.name}" in doc


def test_scrubber_finds_private_ids_wherever_they_are() -> None:
    org = "e574b1da-0000-4000-8000-123456789abc"
    records: scrub_transcript.Json = [
        {"type": "session-owner", "organizationUuid": org},
        {"compactMetadata": {"preCompactOrganizations": [org]}},
    ]
    assert scrub_transcript.ids_under_id_keys(records) == {org}
    scrubber = scrub_transcript.Scrubber("/w", "/h", [], frozenset({org}))
    assert scrubber.record({"org_id": org, "text": f"org {org}"}) == {
        "org_id": scrub_transcript.ZERO_ID,
        "text": f"org {scrub_transcript.ZERO_ID}",
    }


def test_scrubber_refuses_private_words() -> None:
    assert scrub_transcript.leaks("cwd is ~/x on someones-host", ["someones-host"]) == [
        "someones-host"
    ]
    assert scrub_transcript.leaks("formatting", ["mat"]) == []


def test_scrubber_replaces_paths_ids_and_emails() -> None:
    scrubber = scrub_transcript.Scrubber(
        cwd="/Users/someone/tmp/scratch",
        home="/Users/someone",
        session_ids=["5b0a8e5e-1111-4222-8333-444455556666"],
    )
    record: dict[str, scrub_transcript.Json] = {
        "cwd": "/Users/someone/tmp/scratch",
        "sessionId": "5b0a8e5e-1111-4222-8333-444455556666",
        "organizationUuid": "e574b1da-0000-4000-8000-123456789abc",
        "attachment": {
            "type": "session_context",
            "context": {"userEmail": "The user's email address is someone@example.com."},
        },
        "transcript_path": "/Users/someone/.claude/projects/-Users-someone-tmp-scratch/x.jsonl",
        "requestId": "req_011ChSc3Pxuci2Q4qyfwnkYr",
    }
    assert scrubber.record(record) == {
        "cwd": "/work/scratch",
        "sessionId": "00000000-0000-4000-8000-000000000001",
        "organizationUuid": "00000000-0000-0000-0000-000000000000",
        "attachment": {
            "type": "session_context",
            "context": {"userEmail": "The user's email address is [email]."},
        },
        "transcript_path": "~/.claude/projects/-work-scratch/x.jsonl",
        "requestId": "req_fixture0001",
    }
