"""Copies one Claude Code session's transcript files into a fixture folder, scrubbed.

    uv run python scripts/scrub_transcript.py SESSION.jsonl [--hook-input FILE]

Reads `SESSION.jsonl`, its subagent transcripts under `SESSION/subagents/`, and optionally a
file of captured hook inputs (one JSON object per line). Writes them under
`tests/fixtures/claude-code/<version>/`, laid out the way Claude Code lays out
`~/.claude/projects/`, with:

- the session's working directory replaced by `/work/scratch` and the home directory by `~`
- session ids replaced by fixed placeholder ids, in file names too
- account and organization ids zeroed, email addresses and request ids replaced
- Claude Code's own system prompt, tool descriptions and skill and agent listings, and the
  text blocks of `api-request-blob` records (copies of what was sent to the API), replaced by
  `[removed]`

It refuses to write anything, contents or file names, that still matches a pattern in `LEAKS` or
holds the local user name, the host name or any account or organization id it found.
"""

import argparse
import json
import re
import socket
import sys
from pathlib import Path
from typing import cast

ROOT = Path(__file__).parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "claude-code"

SCRATCH = "/work/scratch"
ZERO_ID = "00000000-0000-0000-0000-000000000000"
REMOVED = "[removed]"
ID_KEYS = re.compile(r"^(account|organization)Uuid$|^preCompactOrganizations$")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
API_ID = re.compile(r"\b(req|msg)_[A-Za-z0-9]{12,}")
LEAKS = (re.compile(r"/Users/|/home/|-Users-|-home-|/private/var/"), EMAIL)

type Json = bool | int | float | str | list[Json] | dict[str, Json] | None


def fixture_session_id(number: int) -> str:
    return f"00000000-0000-4000-8000-{number:012d}"


def encode_project_dir(cwd: str) -> str:
    """How Claude Code names a project's folder under `~/.claude/projects/`."""
    return re.sub(r"[^A-Za-z0-9]", "-", cwd)


def ids_under_id_keys(value: Json, key: str = "") -> set[str]:
    """Every UUID stored under an account or organization key, however deep."""
    if ID_KEYS.match(key):
        return set(UUID.findall(json.dumps(value)))
    if isinstance(value, list):
        return {found for item in value for found in ids_under_id_keys(item)}
    if isinstance(value, dict):
        return {found for name, item in value.items() for found in ids_under_id_keys(item, name)}
    return set()


class Scrubber:
    def __init__(
        self, cwd: str, home: str, session_ids: list[str], private_ids: frozenset[str] = frozenset()
    ) -> None:
        pairs = {
            cwd: SCRATCH,
            encode_project_dir(cwd): encode_project_dir(SCRATCH),
            home: "~",
            encode_project_dir(home): "-HOME",
        }
        for number, session_id in enumerate(session_ids, start=1):
            pairs[session_id] = fixture_session_id(number)
        for private_id in private_ids:
            pairs[private_id] = ZERO_ID
        self.pairs = sorted(pairs.items(), key=lambda pair: -len(pair[0]))
        self.api_ids: dict[str, str] = {}

    def text(self, value: str) -> str:
        for old, new in self.pairs:
            value = value.replace(old, new)
        value = EMAIL.sub("[email]", value)
        return API_ID.sub(self._api_id, value)

    def _api_id(self, match: re.Match[str]) -> str:
        found = match.group(0)
        if found not in self.api_ids:
            self.api_ids[found] = f"{match.group(1)}_fixture{len(self.api_ids) + 1:04d}"
        return self.api_ids[found]

    def value(self, value: Json, key: str = "") -> Json:
        if ID_KEYS.match(key):
            return cast(Json, json.loads(UUID.sub(ZERO_ID, json.dumps(value))))
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.value(item) for item in value]
        if isinstance(value, dict):
            return {name: self.value(item, name) for name, item in value.items()}
        return value

    def record(self, record: dict[str, Json]) -> dict[str, Json]:
        return trim_prompts(cast(dict[str, Json], self.value(record)))


def trim_prompts(record: dict[str, Json]) -> dict[str, Json]:
    """Replaces Claude Code's own system prompt and tool descriptions, keeping their shape."""
    shape = record.get("shape")
    if record.get("type") == "api-request-shape" and isinstance(shape, dict):
        for block in _dicts(shape.get("system")):
            block["text"] = REMOVED
        for tool in _dicts(shape.get("tools")):
            tool["description"] = REMOVED
            tool["input_schema"] = {}
    message = record.get("message")
    if record.get("type") == "api-request-blob" and isinstance(message, dict):
        content = message.get("content")
        if isinstance(content, str):
            message["content"] = REMOVED
        for block in _dicts(content):
            if "text" in block:
                block["text"] = REMOVED
    attachment = record.get("attachment")
    if isinstance(attachment, dict) and attachment.get("type") == "prompt_snapshot":
        prompt = attachment.get("systemPrompt")
        if isinstance(prompt, list):
            attachment["systemPrompt"] = [REMOVED for _ in prompt]
        for tool in _dicts(attachment.get("tools")):
            tool["description"] = REMOVED
            tool["schema"] = {}
    if isinstance(attachment, dict) and attachment.get("type") == "skill_listing":
        attachment["content"] = REMOVED
        record["rendered"] = [{"content": REMOVED}]
    if isinstance(attachment, dict) and attachment.get("type") == "agent_listing_delta":
        lines = attachment.get("addedLines")
        if isinstance(lines, list):
            attachment["addedLines"] = [REMOVED for _ in lines]
        record["rendered"] = [{"content": REMOVED}]
    return record


def _dicts(value: Json) -> list[dict[str, Json]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def read_jsonl(path: Path) -> list[dict[str, Json]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [cast(dict[str, Json], json.loads(line)) for line in lines if line.strip()]


def jsonl_text(records: list[dict[str, Json]]) -> str:
    return "".join(compact_json(record) + "\n" for record in records)


def compact_json(value: Json) -> str:
    """JSON the way Claude Code writes it: no spaces after separators."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def leaks(text: str, private: list[str]) -> list[str]:
    """What in `text` matches a pattern in `LEAKS` or names one of the `private` words."""
    patterns = [*LEAKS, *(re.compile(rf"\b{re.escape(word)}\b", re.IGNORECASE) for word in private)]
    return [match.group(0) for pattern in patterns for match in pattern.finditer(text)]


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("session", type=Path, help="the session's .jsonl transcript")
    parser.add_argument("--hook-input", type=Path, help="captured hook inputs, one per line")
    args = parser.parse_args()
    session_path = cast(Path, args.session)
    hook_path = cast(Path | None, args.hook_input)

    records = read_jsonl(session_path)
    cwd = next(str(record["cwd"]) for record in records if "cwd" in record)
    version = next(str(record["version"]) for record in records if "version" in record)
    session_ids = [session_path.stem]
    hooks = read_jsonl(hook_path) if hook_path else []
    for hook in hooks:
        if hook.get("session_id") not in session_ids:
            session_ids.append(str(hook["session_id"]))
    folder = session_path.parent / session_path.stem
    sources = [session_path, *sorted(path for path in folder.rglob("*") if path.is_file())]
    everything = [
        record for source in sources if source.suffix == ".jsonl" for record in read_jsonl(source)
    ]
    private_ids = ids_under_id_keys(cast(Json, [*everything, *hooks])) - {ZERO_ID}
    scrubber = Scrubber(cwd, str(Path.home()), session_ids, frozenset(private_ids))
    private = [Path.home().name, socket.gethostname().split(".")[0], *private_ids]

    out = FIXTURES / version
    project = out / "projects" / encode_project_dir(SCRATCH)
    outputs: dict[Path, str] = {}
    for source in sources:
        relative = source.relative_to(session_path.parent).as_posix()
        target = project / scrubber.text(relative)
        if source.suffix == ".jsonl":
            outputs[target] = jsonl_text([scrubber.record(r) for r in read_jsonl(source)])
        else:
            data = cast(Json, json.loads(source.read_text(encoding="utf-8")))
            outputs[target] = compact_json(scrubber.value(data))
    if hooks:
        outputs[out / "hook-input.jsonl"] = jsonl_text([scrubber.record(h) for h in hooks])

    texts = [*outputs.values(), *(target.relative_to(ROOT).as_posix() for target in outputs)]
    found = sorted({hit for text in texts for hit in leaks(text, private)})
    if found:
        sys.exit(f"refusing to write: still contains {found}")
    for target, text in outputs.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        print(f"wrote {target.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
