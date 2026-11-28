"""Every chart renders from fixture data, at a fixed size, under stable file names."""

import json
import struct
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from chart_fixtures import chart_summary
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.image import imread
from matplotlib.lines import Line2D

from backread_exp import charts

STEMS = [
    "main",
    "three-models",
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
    return json.loads(json.dumps(chart_summary(third=True)))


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
    # The page colour appears only as the ring around markers, never as a fill.
    assert f"fill: {charts.DARK.page}" not in dark_svg

    corner = imread(next(p for p in rendered if p.name == "main-dark.png"))[0, 0]
    assert tuple(round(float(c) * 255) for c in corner[:3]) == (0x0D, 0x11, 0x17)


def test_output_is_deterministic(summary: dict[str, Any], tmp_path: Path) -> None:
    first = charts.render(summary, tmp_path / "a")
    second = charts.render(summary, tmp_path / "b")
    for a, b in zip(first, second, strict=True):
        assert a.read_bytes() == b.read_bytes(), a.name


def test_optional_sections_are_skipped_and_old_copies_removed(
    summary: dict[str, Any], tmp_path: Path
) -> None:
    charts.render(summary, tmp_path)
    trimmed = {
        **summary,
        "flip": None,
        "second_model": None,
        "shared_questions": None,
        "third_model": None,
        "shared_all": None,
    }
    names = {path.name for path in charts.render(trimmed, tmp_path)}
    assert not any(name.startswith(("flip-", "second-model-", "three-models-")) for name in names)
    assert "main-light.svg" in names
    on_disk = {path.name for path in tmp_path.iterdir()}
    assert on_disk == names


def test_main_chart_survives_undefined_intervals(summary: dict[str, Any], tmp_path: Path) -> None:
    arms = json.loads(json.dumps(summary["main"]["arms"]))
    for arm in arms.values():
        arm["score"]["low"] = arm["score"]["high"] = None
    trimmed = {**summary, "main": {**summary["main"], "arms": arms}}
    assert charts.main_chart(trimmed, charts.LIGHT) is not None


def test_main_chart_has_reference_lines_and_joins_and_no_legend(summary: dict[str, Any]) -> None:
    fig = charts.main_chart(summary, charts.LIGHT)
    assert fig is not None
    ax = fig.axes[0]
    lines: list[Line2D] = list(ax.get_lines())
    dashed = [line for line in lines if line.get_linestyle() == "--"]
    assert len(dashed) == 2  # floor and ceiling
    joins = [
        line
        for line in lines
        if np.asarray(line.get_xdata()).size == 2 and line.get_color() == charts.LIGHT.muted
    ]
    assert len(joins) == 3  # summary to summary-big; summary to search to search-nudged
    assert ax.get_legend() is None
    texts = [t.get_text() for t in ax.texts]
    for arm in charts.PLOTTED:
        assert any(t.startswith(f"{arm} ") for t in texts), arm
    assert any(t.startswith("floor ") for t in texts)
    assert any(t.startswith("ceiling ") for t in texts)


def test_cycles_chart_uses_cycles_every_arm_shares(summary: dict[str, Any]) -> None:
    arms = json.loads(json.dumps(summary["main"]["arms"]))
    arms["ceiling"]["by_cycle"] = [c for c in arms["ceiling"]["by_cycle"] if c["cycle"] == 0]
    one_shared = {**summary, "main": {**summary["main"], "arms": arms}}
    assert charts.cycles_chart(one_shared, charts.LIGHT) is None


def test_labels_near_full_rates_stay_inside(summary: dict[str, Any]) -> None:
    arms = json.loads(json.dumps(summary["main"]["arms"]))
    for arm in arms.values():
        arm["trap_rate"].update(point=1.0, low=0.9, high=1.0)
        for state in arm["by_state"].values():
            state.update(recovery_rate=1.0, search_rate=1.0)
    full = {**summary, "main": {**summary["main"], "arms": arms}}
    for draw in (charts.stale_trap_chart, charts.recovery_chart):
        fig = draw(full, charts.LIGHT)
        assert fig is not None
        canvas = fig.canvas
        assert isinstance(canvas, FigureCanvasAgg)
        renderer = canvas.get_renderer()
        width = fig.bbox.width
        for ax in fig.axes:
            for text in ax.texts:
                box = text.get_window_extent(renderer)
                assert box.x0 >= 0 and box.x1 <= width, (draw.__name__, text.get_text())
        panels = fig.axes
        if draw is charts.stale_trap_chart:
            # The left panel's labels stay left of the right panel.
            right_start = panels[1].get_window_extent(renderer).x0
            for text in panels[0].texts:
                assert text.get_window_extent(renderer).x1 <= right_start, text.get_text()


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
    spread = charts._spread  # pyright: ignore[reportPrivateUsage]
    placed = spread({"a": 0.5, "b": 0.51, "c": 0.9}, gap=0.05)
    assert placed["b"] - placed["a"] == pytest.approx(0.05)
    assert placed["a"] + placed["b"] == pytest.approx(1.01)  # centred on their values
    assert placed["c"] == 0.9  # no collision, so it stays put
    edge = spread({"a": 0.99, "b": 1.0, "c": 0.0, "d": 0.01}, gap=0.05)
    assert max(edge.values()) <= 1.0
    assert min(edge.values()) >= 0.0


def test_command_reads_summary_json(
    summary: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "summary.json"
    source.write_text(json.dumps(summary), encoding="utf-8")
    charts.main(["--summary", str(source), "--out", str(tmp_path / "out")])
    printed = capsys.readouterr().out.split()
    assert len(printed) == len(STEMS) * 4
    assert (tmp_path / "out" / "main-dark.svg").exists()
