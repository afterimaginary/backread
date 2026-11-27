"""The whole pipeline runs offline: memories, the three runs, the analysis and the charts, with
fake models, no key and no network, and `report` regenerates the same files from the traces.

Integration tests: loading the cases needs tiktoken's `cl100k_base` file, so these run under
`make verify` and `make test`.
"""

import hashlib
import os
import shutil
import socket
from collections.abc import Iterator
from pathlib import Path

import pytest
from compactbench.tokens import count_tokens

from backread_exp import cli
from backread_exp.arms import ARMS, Arm
from backread_exp.compact import BUDGETS
from backread_exp.dataset import load_practice
from backread_exp.grid import SECOND_MODEL_ARMS
from backread_exp.offline import FAKE_MEMORY, OUT_DIR
from backread_exp.run import REPO_ROOT, grid
from backread_exp.sample import QuestionSet, read_manifest, select
from backread_exp.trace import read_contexts, read_traces

pytestmark = pytest.mark.integration

CASES = 2
CYCLES = 5
CHARTS = (
    "main",
    "recovery-by-state",
    "stale-and-trap",
    "cycles",
    "families",
    "second-model",
    "flip",
)


def tracked_state() -> dict[str, str]:
    """Every file under the repository's `results/` and `data/` with a hash of its content: the
    offline run's default output included, the other caches aside."""
    return {
        str(path.relative_to(REPO_ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
        for top in ("results", "data")
        for path in (REPO_ROOT / top).rglob("*")
        if path.is_file()
        and ("cache" not in path.relative_to(REPO_ROOT).parts or path.is_relative_to(OUT_DIR))
    }


def files(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


@pytest.fixture(scope="module")
def offline(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """One offline run into a temporary directory, with no API key and every network
    connection refused once the tokenizer file is fetched."""
    count_tokens("fetch the tokenizer file")
    load_practice()
    before = tracked_state()
    out = tmp_path_factory.mktemp("offline")

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("the offline run opened a network connection")

    with pytest.MonkeyPatch.context() as patch:
        for key in [key for key in os.environ if key.startswith(("GIT_", "ANTHROPIC_"))]:
            patch.delenv(key)
        patch.setattr(socket.socket, "connect", refuse)
        patch.setattr(socket, "create_connection", refuse)
        assert cli.main(["offline", "--out", str(out)]) == 0
    assert tracked_state() == before, "the offline run wrote to results/ or data/"
    yield out


def test_memories_are_made_at_both_budgets(offline: Path) -> None:
    for budget in BUDGETS:
        saved = list((offline / "memories" / str(budget)).glob("*/*.json"))
        assert len(saved) == CASES * CYCLES


def test_each_run_has_every_question_once(offline: Path) -> None:
    manifest = read_manifest()
    runs: list[tuple[str, QuestionSet, tuple[Arm, ...]]] = [
        ("main-fake", "main", ARMS),
        ("summary-rerun-fake", "main", ("summary",)),
        ("second-model-fake", "second-model", SECOND_MODEL_ARMS),
    ]
    for run_id, question_set, arms in runs:
        traces = list(read_traces(offline / "runs" / run_id))
        expected = grid(select(manifest, question_set, CASES), arms)
        assert sorted(t.question_id for t in traces) == sorted(i.question_id for i in expected)


def test_the_runs_read_the_memories_the_first_step_made(offline: Path) -> None:
    run_dir = offline / "runs" / "main-fake"
    contexts = read_contexts(run_dir)
    by_arm = {t.arm: contexts[t.context_ref] for t in read_traces(run_dir)}
    marker = FAKE_MEMORY.splitlines()[-1]
    assert marker in by_arm["summary"]
    assert marker in by_arm["summary-big"]
    assert marker not in by_arm["ceiling"]
    assert "placeholder memory" not in "".join(contexts.values())


def test_the_report_covers_every_run(offline: Path) -> None:
    assert (offline / "tables.md").read_text().startswith("# Results")
    summary = (offline / "summary.json").read_text()
    assert '"flip": null' not in summary
    assert '"second_model": null' not in summary
    expected = {f"{c}-{t}.{e}" for c in CHARTS for t in ("light", "dark") for e in ("svg", "png")}
    assert {path.name for path in (offline / "charts").iterdir()} == expected


def test_report_regenerates_the_same_files_from_the_traces(offline: Path) -> None:
    before = files(offline / "charts") | {
        name: (offline / name).read_bytes() for name in ("summary.json", "tables.md")
    }
    shutil.rmtree(offline / "charts")
    (offline / "summary.json").unlink()
    (offline / "tables.md").unlink()
    assert cli.main(["report", "--runs", str(offline / "runs"), "--out", str(offline)]) == 0
    after = files(offline / "charts") | {
        name: (offline / name).read_bytes() for name in ("summary.json", "tables.md")
    }
    assert after == before


def test_a_second_offline_run_makes_nothing_new(
    offline: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    traces = {run.name: len(list(read_traces(run))) for run in (offline / "runs").iterdir()}
    capsys.readouterr()
    assert cli.main(["offline", "--out", str(offline)]) == 0
    said = capsys.readouterr().out
    assert "Memories: 0 made" in said
    assert {run.name: len(list(read_traces(run))) for run in (offline / "runs").iterdir()} == traces


def test_report_rewrites_the_blocks_of_a_document(offline: Path) -> None:
    template = (REPO_ROOT / "REPORT.md").read_text()
    document = offline / "REPORT.md"
    document.write_text(template)
    args = ["report", "--runs", str(offline / "runs"), "--out", str(offline)]
    assert cli.main(args) == 0
    assert (REPO_ROOT / "REPORT.md").read_text() == template, "only --out results rewrites it"
    assert cli.main([*args, "--document", str(document)]) == 0
    first = document.read_text()
    assert first != template
    assert "not run yet" not in first  # all three runs are in
    assert 'src="charts/main-light.svg"' in first
    assert cli.main([*args, "--document", str(document)]) == 0
    assert document.read_text() == first
