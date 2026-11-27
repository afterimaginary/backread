"""Rules every tracked file except prose follows: no API key and no sampling parameters.

Credentials are resolved by the SDK from the environment or an `ant auth login` profile, so no
code names a key or the key's variable. The models used here reject sampling parameters, and
CompactBench pins the reader's settings, so none are set anywhere.
"""

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
THIS_FILE = Path(__file__).resolve()  # holds the patterns themselves

FORBIDDEN = {
    "an API key": re.compile(r"sk-ant-"),
    "the API key variable": re.compile(r"ANTHROPIC_API_KEY"),
    "an api_key argument": re.compile(r"\bapi_key\b"),
    "a sampling parameter": re.compile(r"\b(temperature|top_p|top_k)\b"),
}


def checked_files() -> list[Path]:
    """Every tracked or new file git knows of, except Markdown prose and this file."""
    listed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    paths = (ROOT / name for name in listed)
    return [
        path
        for path in paths
        if path.is_file() and path.suffix != ".md" and path.resolve() != THIS_FILE
    ]


def test_files_are_checked() -> None:
    names = {path.relative_to(ROOT).as_posix() for path in checked_files()}
    assert {"src/backread_exp/model.py", "pyproject.toml", "Makefile"} <= names


@pytest.mark.parametrize("rule", FORBIDDEN)
def test_no_file_breaks_the_rule(rule: str) -> None:
    pattern = FORBIDDEN[rule]
    hits = [
        f"{path.relative_to(ROOT)}:{number}"
        for path in checked_files()
        for number, line in enumerate(path.read_text(errors="replace").splitlines(), start=1)
        if pattern.search(line)
    ]
    assert hits == [], f"{rule} found at {', '.join(hits)}"
