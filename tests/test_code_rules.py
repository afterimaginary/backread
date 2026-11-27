"""Rules every tracked source file follows: no API key and no sampling parameters.

Credentials are resolved by the SDK from the environment or an `ant auth login` profile, so no
code names a key or the key's variable. The models used here reject sampling parameters, and
CompactBench pins the reader's settings, so none are set anywhere.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
CHECKED_DIRS = ["src", "tests", "scripts"]
THIS_FILE = Path(__file__).resolve()

FORBIDDEN = {
    "an API key": re.compile(r"sk-ant-"),
    "the API key variable": re.compile(r"ANTHROPIC_API_KEY"),
    "an api_key argument": re.compile(r"\bapi_key\b"),
    "a sampling parameter": re.compile(r"\b(temperature|top_p|top_k)\b"),
}


def checked_files() -> list[Path]:
    files = [
        path
        for directory in CHECKED_DIRS
        for path in (ROOT / directory).rglob("*")
        if path.is_file() and path.suffix in {".py", ".sh", ".json", ".toml"}
    ]
    return sorted(path for path in files if path.resolve() != THIS_FILE)


def test_files_are_checked() -> None:
    assert any(path.name == "model.py" for path in checked_files())


@pytest.mark.parametrize("rule", FORBIDDEN)
def test_no_file_breaks_the_rule(rule: str) -> None:
    pattern = FORBIDDEN[rule]
    hits = [
        f"{path.relative_to(ROOT)}:{number}"
        for path in checked_files()
        for number, line in enumerate(path.read_text().splitlines(), start=1)
        if pattern.search(line)
    ]
    assert hits == [], f"{rule} found at {', '.join(hits)}"
