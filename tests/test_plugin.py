"""The Claude Code plugin: its manifests, the bundled command, and the post-compaction hook."""

import io
import json
import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

import backread
from backread import cli
from backread.hook import DESCRIPTION, MAX_CHARS, line, main

ROOT = Path(__file__).parents[1]
PLUGIN = ROOT / "plugin"
HOME = Path("/home/someone")
SESSION = "00000000-0000-4000-8000-000000000001.jsonl"
FIXTURE = ROOT / "tests" / "fixtures" / "claude-code" / "2.1.327" / "projects" / "-work-scratch"


def frozen_tool_sentence() -> str:
    """The neutral tool sentence in PLAN.md: the first text block under the search tool heading."""
    plan = (ROOT / "PLAN.md").read_text()
    found = re.search(r"^### Search tool\n.*?^```text\n(.*?)\n```", plan, re.M | re.S)
    assert found is not None, "PLAN.md has no neutral tool sentence block"
    return found.group(1)


def run_hook(stdin: str) -> str:
    stdout = io.StringIO()
    assert main(io.StringIO(stdin), stdout) == 0
    return stdout.getvalue()


def test_description_is_the_search_arms_frozen_sentence_adapted() -> None:
    # REPORT.md names `search` as the arm to ship. The hook says what its tool sentence says,
    # changed only where Claude Code differs from the experiment's reader.
    adapted = (
        frozen_tool_sentence()
        .replace("Searches", "searches", 1)  # it follows the command instead of a tool name
        .replace(" in <context>", "")  # Claude Code's summary has no such tag
        .replace("turn ids; at most 3 searches per question.", "handles.")  # backread's output
    )
    assert adapted == DESCRIPTION


@pytest.mark.parametrize(
    ("transcript", "expected"),
    [
        (
            f"/home/someone/.claude/projects/-work-scratch/{SESSION}",
            f"--transcript ~/.claude/projects/-work-scratch/{SESSION}`",
        ),
        (
            f"/srv/claude/projects/-work-scratch/{SESSION}",
            f"--transcript /srv/claude/projects/-work-scratch/{SESSION}`",
        ),
        (
            f"/home/someone/my config/projects/-work/{SESSION}",
            f"--transcript ~/'my config/projects/-work/{SESSION}'`",
        ),
        (
            f"/home/someone/.claude/projects/-{'a' * 120}/{SESSION}",
            f"--transcript '~/.claude/projects/*/{SESSION}'`",
        ),
        (f"/home/someone/{'a' * 300}.jsonl", "`backread search <words>`"),
        (None, "`backread search <words>`"),
    ],
)
def test_line_names_the_transcript_when_it_fits(transcript: str | None, expected: str) -> None:
    text = line(transcript, HOME)
    assert text.startswith("`backread search <words>")
    assert text.endswith(f"{expected} {DESCRIPTION}")
    assert len(text + "\n") < MAX_CHARS
    assert "\n" not in text


def test_the_star_spelling_finds_the_transcript(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("BACKREAD_CACHE_DIR", str(tmp_path / "cache"))
    project = tmp_path / ".claude" / "projects" / f"-{'a' * 120}"
    shutil.copytree(FIXTURE, project)
    text = line(str(project / SESSION), tmp_path)
    command = shlex.split(text.split("`")[1].replace("<words>", "brake pads"))
    assert command[-1] == f"~/.claude/projects/*/{SESSION}"  # unquoted by the shell
    assert cli.main(command[1:]) == 0
    assert "Brake pads: rear pads are at about 30 percent" in capsys.readouterr().out


def test_hook_prints_one_line_after_a_compaction() -> None:
    transcript = f"{Path.home()}/.claude/projects/-work-scratch/{SESSION}"
    hook_input = {"hook_event_name": "SessionStart", "source": "compact"}
    output = run_hook(json.dumps(hook_input | {"transcript_path": transcript}))
    assert output == line(transcript, Path.home()) + "\n"


@pytest.mark.parametrize("source", ["startup", "resume", "clear"])
def test_hook_prints_nothing_when_no_compaction_started_the_session(source: str) -> None:
    assert run_hook(json.dumps({"source": source, "transcript_path": "/t.jsonl"})) == ""


@pytest.mark.parametrize("stdin", ["", "not json", "[1]", '{"transcript_path": 3}'])
def test_hook_prints_the_line_without_a_transcript_for_odd_input(stdin: str) -> None:
    assert run_hook(stdin) == line(None, Path.home()) + "\n"


def test_hooks_json_runs_the_hook_after_compaction() -> None:
    hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text())["hooks"]
    assert list(hooks) == ["SessionStart"]
    [entry] = hooks["SessionStart"]
    assert entry["matcher"] == "compact"
    [hook] = entry["hooks"]
    assert hook["type"] == "command"
    assert hook["command"] == '"${CLAUDE_PLUGIN_ROOT}/scripts/run" backread.hook'


def test_manifests_name_the_plugin_folder() -> None:
    manifest = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())
    marketplace = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
    [entry] = marketplace["plugins"]
    assert manifest["name"] == entry["name"] == "backread"
    assert entry["source"] == "./plugin"
    # No version: Claude Code then versions the plugin by commit, so every change reaches users.
    assert "version" not in manifest


def test_skill_has_its_front_matter() -> None:
    text = (PLUGIN / "skills" / "backread" / "SKILL.md").read_text()
    front = re.match(r"---\nname: backread\ndescription: (.+)\n---\n", text)
    assert front is not None
    assert len(front.group(1)) <= 1024


def test_bundled_package_is_the_source_package() -> None:
    # A symlink inside the marketplace, which Claude Code copies into its plugin cache.
    bundled = PLUGIN / "lib" / "backread"
    assert bundled.is_symlink()
    assert bundled.resolve() == Path(backread.__file__).parent.resolve()


def test_plugin_command_runs_the_bundled_copy() -> None:
    result = subprocess.run(
        [PLUGIN / "bin" / "backread", "search", "brake", "pads", "--transcript", FIXTURE / SESSION],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "Brake pads: rear pads are at about 30 percent" in result.stdout


def test_plugin_hook_command_prints_the_line(tmp_path: Path) -> None:
    hook_input = json.dumps({"source": "compact", "transcript_path": "/srv/projects/-w/s.jsonl"})
    result = subprocess.run(
        [PLUGIN / "scripts" / "run", "backread.hook"],
        input=hook_input,
        capture_output=True,
        text=True,
        check=True,
        cwd=tmp_path,
    )
    assert result.stdout == line("/srv/projects/-w/s.jsonl", Path.home()) + "\n"
    assert len(result.stdout) < MAX_CHARS


def test_plugin_ignores_modules_in_the_working_directory(tmp_path: Path) -> None:
    # A file named like a standard module in the project must not load in place of it.
    (tmp_path / "json.py").write_text("raise SystemExit('loaded json.py from the project')\n")
    result = subprocess.run(
        [PLUGIN / "scripts" / "run", "backread.hook"],
        input="{}",
        capture_output=True,
        text=True,
        check=False,
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.endswith(f"{DESCRIPTION}\n")
