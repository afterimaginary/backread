"""`report` finds each run by its run id, and refuses without a main run; `offline` refuses more
cases than a pilot. The whole pipeline is tested in test_offline.py."""

from dataclasses import replace
from pathlib import Path

import pytest
from analysis_fixtures import trace

from backread_exp import analyze, cli
from backread_exp.report import report
from backread_exp.run import RUN_INFO, RunError
from backread_exp.runs import find_runs
from backread_exp.trace import Trace, TraceWriter


def one_trace(run_id: str, model: str = "fake") -> Trace:
    answer = trace("summary", "c1", 0, "q1", "decision_override", 1.0, model=model)
    return replace(answer, run_id=run_id)


def make_run(runs: Path, run_id: str, *, answered: bool = True) -> Path:
    """A run directory with its `run.json` and, if `answered`, one trace."""
    run_dir = runs / run_id
    run_dir.mkdir(parents=True)
    (run_dir / RUN_INFO).write_text("{}")
    if answered:
        with TraceWriter(run_dir) as writer:
            writer.write(replace(one_trace(run_id), context_ref=writer.store_context("")))
    return run_dir


def test_runs_are_found_by_run_id(tmp_path: Path) -> None:
    pilot = make_run(tmp_path, "main-pilot")
    rest = make_run(tmp_path, "main-claude-haiku-5-5")
    rerun = make_run(tmp_path, "summary-rerun-claude-haiku-5-5")
    second = make_run(tmp_path, "second-model-claude-sonnet-5-5")
    make_run(tmp_path, "scratch")
    (tmp_path / "main-not-a-run").mkdir()
    runs = find_runs(tmp_path)
    assert runs.main == (rest, pilot)
    assert runs.summary_rerun == (rerun,)
    assert runs.second_model == (second,)


def test_the_other_runs_are_optional(tmp_path: Path) -> None:
    make_run(tmp_path, "main-fake")
    runs = find_runs(tmp_path)
    assert (runs.summary_rerun, runs.second_model) == ((), ())


def test_a_run_with_no_traces_is_left_out(tmp_path: Path) -> None:
    make_run(tmp_path, "main-claude-haiku-5-5", answered=False)
    with pytest.raises(RunError, match="no main run"):
        find_runs(tmp_path)


def test_traces_that_cannot_be_one_run_are_refused_by_name(tmp_path: Path) -> None:
    make_run(tmp_path, "main-a")
    second = make_run(tmp_path, "main-b", answered=False)
    with TraceWriter(second) as writer:
        other = one_trace("main-b", model="another-model")
        writer.write(replace(other, context_ref=writer.store_context("")))
    with pytest.raises(RunError, match="main-a, main-b: a run has one reader model"):
        report(tmp_path, tmp_path / "out")


def test_no_main_run_is_refused(tmp_path: Path) -> None:
    make_run(tmp_path, "second-model-fake")
    with pytest.raises(RunError, match="no main run"):
        find_runs(tmp_path)


def test_the_command_says_why_it_wrote_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    assert cli.main(["report", "--runs", str(tmp_path), "--out", str(out)]) == 1
    assert "no main run" in capsys.readouterr().err
    assert not out.exists()


def test_offline_refuses_more_cases_than_a_pilot(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["offline", "--cases", "4", "--out", str(tmp_path / "out")]) == 2
    assert "at most 3 cases" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_a_bad_ledger_is_refused_by_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(analyze, "manifest_case_order", lambda: ["c1"])
    make_run(tmp_path, "main-fake")
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("{not json\n")
    document = tmp_path / "REPORT.md"
    document.write_text("# Report\n")
    with pytest.raises(RunError, match=r"ledger\.jsonl:1 is not a ledger entry"):
        report(tmp_path, tmp_path / "out", document, ledger)
