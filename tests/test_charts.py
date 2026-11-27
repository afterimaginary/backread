"""Every chart renders from fixture data, at a fixed size, under stable file names."""

import json
import struct
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest
from chart_fixtures import chart_summary

from backread_exp import charts

STEMS = [
    "main",
    "recovery-by-state",
    "stale-and-trap",
    "cycles",
    "families",
    "second-model",
    "flip",
]


@pytest.fixture(scope="module")
def summary() -> dict[str, Any]:
    # Round-trip through JSON, as the command reads it.
    return json.loads(json.dumps(chart_summary()))


@pytest.fixture(scope="module")
def rendered(summary: dict[str, Any], tmp_path_factory: pytest.TempPathFactory) -> list[Path]:
    return charts.render(summary, tmp_path_factory.mktemp("charts"))


def png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def test_every_chart_renders_in_both_themes_and_formats(rendered: list[Path]) -> None:
    assert list(charts.CHARTS) == STEMS
    expected = [
        f"{stem}-{theme}.{ext}"
        for stem in STEMS
        for theme in ("light", "dark")
        for ext in ("svg", "png")
    ]
    assert [path.name for path in rendered] == expected
    assert all(path.stat().st_size > 0 for path in rendered)


def test_fixed_sizes(rendered: list[Path]) -> None:
    for path in rendered:
        if path.suffix == ".png":
            assert png_size(path) == (1600, 1000), path.name
        else:
            root = ET.parse(path).getroot()
            assert (root.get("width"), root.get("height")) == ("576pt", "360pt"), path.name


def test_svg_text_is_drawn_as_paths(rendered: list[Path]) -> None:
    # No <text> elements, so the SVG doesn't depend on fonts the viewer has.
    for path in rendered:
        if path.suffix == ".svg":
            assert "<text" not in path.read_text(encoding="utf-8"), path.name


def test_svg_background_is_transparent_and_png_is_filled(rendered: list[Path]) -> None:
    dark_svg = next(p for p in rendered if p.name == "main-dark.svg").read_text(encoding="utf-8")
    assert charts.DARK.page not in dark_svg.split('<g id="axes_1">')[0]
    from matplotlib.image import imread

    corner = imread(next(p for p in rendered if p.name == "main-dark.png"))[0, 0]
    assert tuple(round(float(c) * 255) for c in corner[:3]) == (0x0D, 0x11, 0x17)


def test_output_is_deterministic(summary: dict[str, Any], tmp_path: Path) -> None:
    first = charts.render(summary, tmp_path / "a")
    second = charts.render(summary, tmp_path / "b")
    for a, b in zip(first, second, strict=True):
        assert a.read_bytes() == b.read_bytes(), a.name


def test_optional_sections_are_skipped(summary: dict[str, Any], tmp_path: Path) -> None:
    trimmed = {**summary, "flip": None, "second_model": None, "shared_questions": None}
    names = {path.name for path in charts.render(trimmed, tmp_path)}
    assert not any(name.startswith(("flip-", "second-model-")) for name in names)
    assert "main-light.svg" in names


def test_main_chart_survives_undefined_intervals(summary: dict[str, Any], tmp_path: Path) -> None:
    arms = json.loads(json.dumps(summary["main"]["arms"]))
    for arm in arms.values():
        arm["score"]["low"] = arm["score"]["high"] = None
    trimmed = {**summary, "main": {**summary["main"], "arms": arms}}
    assert charts.main_chart(trimmed, charts.LIGHT) is not None


def test_subtitle_states_model_cases_and_questions(summary: dict[str, Any]) -> None:
    assert charts.main_subtitle(summary) == (
        "Claude Haiku 5.5 · 6 cases · 192 questions per arm · bars are 95% intervals"
    )


def test_text_helpers() -> None:
    assert charts.model_name("claude-sonnet-5-5") == "Claude Sonnet 5.5"
    assert charts.model_name("fake") == "fake"
    assert [charts.tokens_text(v) for v in (350, 1_000, 1_500, 10_000, 26_400)] == [
        "350",
        "1K",
        "1.5K",
        "10K",
        "26K",
    ]
    assert charts.percent(None) == "n/a"
    assert charts.percent(0.125) == "12%"
    assert charts.family_name("numeric_precision") == "numeric precision"


def test_labels_are_spread_apart() -> None:
    spread = charts._spread({"a": 0.5, "b": 0.51, "c": 0.9}, gap=0.05)  # pyright: ignore[reportPrivateUsage]
    assert spread["b"] - spread["a"] >= 0.05 - 1e-9
    assert spread["c"] - spread["b"] >= 0.05 - 1e-9
    assert min(spread.values()) >= 0


def test_command_reads_summary_json(
    summary: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "summary.json"
    source.write_text(json.dumps(summary), encoding="utf-8")
    charts.main(["--summary", str(source), "--out", str(tmp_path / "out")])
    printed = capsys.readouterr().out.split()
    assert len(printed) == len(STEMS) * 4
    assert (tmp_path / "out" / "main-dark.svg").exists()
