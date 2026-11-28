# matplotlib's plotting calls take untyped **kwargs, which strict pyright reports at every call.
# pyright: reportUnknownMemberType=false, reportUnknownArgumentType=false
# pyright: reportUnknownVariableType=false
"""Charts generated from summary.json: the main chart and the supporting charts, light and dark.

    uv run python -m backread_exp.charts [--summary results/summary.json] [--out results/charts]

Every chart is written four times, `<name>-light.svg`, `<name>-dark.svg`, `<name>-light.png` and
`<name>-dark.png`, at a fixed size in the font matplotlib ships (DejaVu Sans), with SVG text drawn
as paths so it looks the same wherever it is shown. The two themes match GitHub's light and dark
pages, so a README can switch between them with `<picture>` and `prefers-color-scheme`. SVGs have
a transparent background; PNGs are filled with the theme's page colour.

Arms that see the same memory share a hue family: `summary`, `search` and `search-nudged` (the
1,024-token memory) are steps of one blue, `summary-big` is orange, and `floor` and `ceiling` are
neutral. Every mark colour clears 3:1 against its page. The blues are ordered by contrast with the
page, so the arm that does the most (`search-nudged`) is the darkest on light and the lightest on
dark. Every arm is named beside its mark, on the axis or in a legend, so colour never carries
identity alone.

A chart whose section of the summary is missing (no second `summary` run, no second-model run)
is skipped, and any earlier copy of it in the output directory is removed. Nothing here reads
traces or touches the network: the charts depend on summary.json alone. The file names are
stable so the README and report can link to them.
"""

import argparse
import json
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import matplotlib
from matplotlib.axes import Axes
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.ticker import FixedLocator, FuncFormatter, NullLocator, PercentFormatter
from matplotlib.transforms import Bbox
from matplotlib.typing import RcKeyType

from backread_exp.analyze import ARMS, FAMILIES, SEARCH_ARMS, STATES

# --- Themes ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Theme:
    name: str
    page: str
    """GitHub's page background: the PNG fill, and the ring drawn around markers."""
    ink: str
    secondary: str
    muted: str
    grid: str
    axis: str
    arms: dict[str, str]
    models: tuple[str, str, str]
    """The main, second and third model's bars: three steps of one green, darkest on light and
    lightest on dark for the third, the strongest."""


LIGHT = Theme(
    name="light",
    page="#ffffff",
    ink="#1f2328",
    secondary="#59636e",
    muted="#818b98",
    grid="#e8ebef",
    axis="#d1d9e0",
    arms={
        "floor": "#8b949e",
        "summary": "#3987e5",
        "summary-big": "#eb6834",
        "search": "#1c5cab",
        "search-nudged": "#0d366b",
        "ceiling": "#59636e",
    },
    models=("#2a9d7f", "#1b7a62", "#0c4a3a"),
)

DARK = Theme(
    name="dark",
    page="#0d1117",
    ink="#f0f6fc",
    secondary="#9198a1",
    muted="#7d8590",
    grid="#21262d",
    axis="#3d444d",
    arms={
        "floor": "#6e7681",
        "summary": "#2a78d6",
        "summary-big": "#e0682e",
        "search": "#6da7ec",
        "search-nudged": "#b7d3f6",
        "ceiling": "#b1bac4",
    },
    models=("#2f9e7f", "#5cc4a4", "#a8e6d2"),
)

THEMES = (LIGHT, DARK)

# --- Sizes -----------------------------------------------------------------------------------

WIDTH, HEIGHT = 8.0, 5.0
"""Every chart's size in inches: 576 x 360 pt in the SVG."""
PNG_DPI = 200
"""PNGs are 1600 x 1000 pixels."""

FONT = "DejaVu Sans"
TITLE_SIZE, SUBTITLE_SIZE, LABEL_SIZE, TICK_SIZE = 13.0, 9.5, 9.0, 8.5

RC: dict[RcKeyType, Any] = {
    "font.family": FONT,
    "font.size": LABEL_SIZE,
    "svg.fonttype": "path",
    "svg.hashsalt": "backread",
    "axes.unicode_minus": False,
}
"""Fixed fonts, and fixed ids in the SVG so the same summary gives the same bytes."""

PLOT = {"left": 0.13, "right": 0.84, "top": 0.82, "bottom": 0.13}
"""The plot area in figure fractions, below the title and subtitle."""

LABEL_FLIP = 0.7
"""In the two-panel dot charts, a value label for an interval ending past this goes before it."""

MARKER_SIZE = 9.0
NO_SEARCH, SEARCH = "o", "D"
"""Marker shapes: arms without the search tool are circles, the two search arms diamonds."""


def _marker(arm: str) -> str:
    return SEARCH if arm in SEARCH_ARMS else NO_SEARCH


# --- Text ------------------------------------------------------------------------------------


def model_name(model: str) -> str:
    """`claude-haiku-5-5` as `Claude Haiku 5.5`; anything else unchanged."""
    match = re.fullmatch(r"claude-([a-z]+)-(\d+)-(\d+)", model)
    if not match:
        return model
    family, major, minor = match.groups()
    return f"Claude {family.title()} {major}.{minor}"


def family_name(family: str) -> str:
    return family.replace("_", " ")


def tokens_text(value: float) -> str:
    """1,500 as 1.5K, 26,000 as 26K, 350 as 350."""
    if value < 1_000:
        return f"{value:.0f}"
    thousands = value / 1_000
    return f"{thousands:.1f}K" if thousands < 10 and thousands % 1 else f"{thousands:.0f}K"


def percent(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.0f}%"


def score_text(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def questions_per_arm(run: dict[str, Any]) -> str:
    counts = {arm["questions"] for arm in run["arms"].values()}
    if len(counts) == 1:
        return f"{counts.pop():,} questions per arm"
    return f"{run['questions']:,} questions in all"


def main_subtitle(summary: dict[str, Any]) -> str:
    run = summary["main"]
    cases = len(run["cases"])
    return (
        f"{model_name(run['model'])} · {cases} case{'s' * (cases != 1)} · "
        f"{questions_per_arm(run)} · bars are 95% intervals"
    )


def _plain_tick(value: float, _: object) -> str:
    return f"{value:g}"


def _tokens_tick(value: float, _: object) -> str:
    return tokens_text(value)


# --- Shared drawing --------------------------------------------------------------------------


def _figure(theme: Theme, title: str, subtitle: str) -> Figure:
    fig = Figure(figsize=(WIDTH, HEIGHT), facecolor=theme.page)
    FigureCanvasAgg(fig)
    fig.text(0.035, 0.94, title, fontsize=TITLE_SIZE, fontweight="bold", color=theme.ink)
    fig.text(0.035, 0.885, subtitle, fontsize=SUBTITLE_SIZE, color=theme.secondary)
    return fig


def _style(ax: Axes, theme: Theme, *, grid_axis: Literal["x", "y"] = "y") -> None:
    ax.set_facecolor("none")
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(theme.axis)
        ax.spines[side].set_linewidth(1.0)
    ax.tick_params(colors=theme.axis, labelcolor=theme.secondary, labelsize=TICK_SIZE, length=0)
    ax.tick_params(axis="both", which="minor", length=0)
    ax.grid(True, axis=grid_axis, color=theme.grid, linewidth=1.0)
    ax.set_axisbelow(True)


def _axis_label(ax: Axes, theme: Theme, *, x: str | None = None, y: str | None = None) -> None:
    if x is not None:
        ax.set_xlabel(x, color=theme.secondary, fontsize=LABEL_SIZE, labelpad=8)
    if y is not None:
        ax.set_ylabel(y, color=theme.secondary, fontsize=LABEL_SIZE, labelpad=8)


def _dot(
    ax: Axes,
    theme: Theme,
    x: float,
    y: float,
    arm: str,
    *,
    size: float = MARKER_SIZE,
    ring: float = 2.0,
) -> None:
    """One arm's marker, ringed in the page colour so it stays legible over lines."""
    ax.plot(
        [x],
        [y],
        marker=_marker(arm),
        markersize=size * (0.9 if arm in SEARCH_ARMS else 1.0),
        color=theme.arms[arm],
        markeredgecolor=theme.page,
        markeredgewidth=ring,
        linestyle="none",
        zorder=4,
        clip_on=False,
    )


def _value_label(
    ax: Axes,
    theme: Theme,
    x: float,
    y: float,
    text: str,
    *,
    patch: bool = False,
    before: bool = False,
) -> None:
    """A value just past the end of a bar or interval, or with `before` just ahead of `x`. With
    `patch`, it sits on a page-coloured patch so a reference line behind it doesn't strike
    through it."""
    ax.annotate(
        text,
        (x, y),
        xytext=(-6 if before else 6, 0),
        textcoords="offset points",
        ha="right" if before else "left",
        va="center",
        fontsize=TICK_SIZE,
        color=theme.ink,
        bbox=(
            {"boxstyle": "square,pad=0.15", "facecolor": theme.page, "edgecolor": "none"}
            if patch
            else None
        ),
        zorder=6,
        annotation_clip=False,
    )


def _overlaps(box: Bbox, others: Sequence[Bbox]) -> bool:
    return any(box.overlaps(other) for other in others)


def _place_label(
    ax: Axes,
    theme: Theme,
    x: float,
    y: float,
    text: str,
    taken: list[Bbox],
) -> None:
    """Write `text` beside (x, y) in the first spot clear of `taken` and inside the plot area."""
    fig = ax.get_figure()
    assert isinstance(fig, Figure)
    renderer = fig.canvas.get_renderer()  # pyright: ignore[reportAttributeAccessIssue]
    area = ax.get_window_extent(renderer)
    spots = [
        (9, 0, "left", "center"),
        (-9, 0, "right", "center"),
        (0, 10, "center", "bottom"),
        (0, -10, "center", "top"),
        (9, 9, "left", "bottom"),
        (9, -9, "left", "top"),
        (-9, 9, "right", "bottom"),
        (-9, -9, "right", "top"),
    ]
    first = None
    for dx, dy, ha, va in spots:
        label = ax.annotate(
            text,
            (x, y),
            xytext=(dx, dy),
            textcoords="offset points",
            ha=ha,
            va=va,
            fontsize=LABEL_SIZE,
            color=theme.ink,
            zorder=5,
        )
        box = label.get_window_extent(renderer).padded(2)
        inside = area.containsx(box.x0) and area.containsx(box.x1)
        inside = inside and area.containsy(box.y0) and area.containsy(box.y1)
        if inside and not _overlaps(box, taken):
            taken.append(box)
            if first is not None:
                first.remove()
            return
        if first is None:
            first = label
        else:
            label.remove()
    assert first is not None
    taken.append(first.get_window_extent(renderer))


def _point_box(ax: Axes, x: float, y: float, half: float = 7.0) -> Bbox:
    """A marker's footprint in display coordinates, `half` points each way."""
    fig = ax.get_figure()
    assert isinstance(fig, Figure)
    px, py = ax.transData.transform((x, y))
    h = half * fig.dpi / 72
    return Bbox.from_extents(px - h, py - h, px + h, py + h)


def _span_box(ax: Axes, x: float, low: float, high: float) -> Bbox:
    """An interval bar's footprint in display coordinates."""
    fig = ax.get_figure()
    assert isinstance(fig, Figure)
    x0, y0 = ax.transData.transform((x, low))
    _, y1 = ax.transData.transform((x, high))
    h = 3 * fig.dpi / 72
    return Bbox.from_extents(x0 - h, y0, x0 + h, y1)


def _legend_marks(
    fig: Figure, theme: Theme, entries: Sequence[tuple[str, dict[str, Any]]], y: float = 0.835
) -> None:
    """A one-row legend under the subtitle: a mark, then its name."""
    x = 0.035
    for name, style in entries:
        mark: dict[str, Any] = {
            "linestyle": "none",
            "markeredgecolor": theme.page,
            "markeredgewidth": 1.5,
            **style,
        }
        fig.lines.append(Line2D([x + 0.008], [y], transform=fig.transFigure, **mark))
        text = fig.text(x + 0.026, y, name, va="center", fontsize=LABEL_SIZE, color=theme.secondary)
        width = text.get_window_extent(fig.canvas.get_renderer()).width / fig.bbox.width  # pyright: ignore[reportAttributeAccessIssue]
        x += 0.026 + width + 0.035


# --- Main chart ------------------------------------------------------------------------------

PLOTTED = ("summary", "summary-big", "search", "search-nudged")
"""The arms drawn as points; `floor` and `ceiling` are reference lines."""
JOINS = (("summary", "summary-big"), ("summary", "search", "search-nudged"))


def main_chart(summary: dict[str, Any], theme: Theme) -> Figure | None:
    """Score against mean tokens per question, one point per arm, with 95% intervals."""
    arms = summary["main"]["arms"]
    plotted = [arm for arm in PLOTTED if arm in arms and arms[arm]["score"]["point"] is not None]
    if not plotted:
        return None
    fig = _figure(theme, "Score against tokens per question", main_subtitle(summary))
    ax = fig.add_axes(
        (PLOT["left"], PLOT["bottom"], PLOT["right"] - PLOT["left"], PLOT["top"] - PLOT["bottom"])
    )
    _style(ax, theme)

    xs = {arm: arms[arm]["tokens_per_question"] for arm in plotted}
    low, high = min(xs.values()), max(xs.values())
    ax.set_xscale("log")
    ax.set_xlim(low / 1.6, high * 1.8)
    ax.set_ylim(0, 1)
    ax.yaxis.set_major_locator(FixedLocator([0, 0.25, 0.5, 0.75, 1.0]))
    ax.yaxis.set_major_formatter(FuncFormatter(_plain_tick))
    ticks = [
        m * 10**e for e in range(1, 7) for m in (1, 2, 5) if low / 1.6 <= m * 10**e <= high * 1.8
    ]
    ax.xaxis.set_major_locator(FixedLocator(ticks))
    ax.xaxis.set_minor_locator(NullLocator())
    ax.xaxis.set_major_formatter(FuncFormatter(_tokens_tick))
    _axis_label(ax, theme, x="Mean tokens per question (log scale)", y="Score")

    for name in ("floor", "ceiling"):
        if name not in arms or arms[name]["score"]["point"] is None:
            continue
        value = arms[name]["score"]["point"]
        ax.axhline(value, color=theme.muted, linewidth=1.2, linestyle=(0, (4, 3)), zorder=2)
        ax.text(
            1.015,
            value,
            f"{name} {score_text(value)}",
            transform=ax.get_yaxis_transform(),
            ha="left",
            va="bottom",
            fontsize=LABEL_SIZE,
            color=theme.ink,
        )
        ax.text(
            1.015,
            value,
            f"{tokens_text(arms[name]['tokens_per_question'])} tokens",
            transform=ax.get_yaxis_transform(),
            ha="left",
            va="top",
            fontsize=TICK_SIZE,
            color=theme.secondary,
        )

    for join in JOINS:
        path = [arm for arm in join if arm in plotted]
        if len(path) > 1:
            ax.plot(
                [xs[arm] for arm in path],
                [arms[arm]["score"]["point"] for arm in path],
                color=theme.muted,
                linewidth=1.0,
                zorder=2,
            )

    taken: list[Bbox] = []
    for arm in plotted:
        score = arms[arm]["score"]
        x, y = xs[arm], score["point"]
        if score["low"] is not None and score["high"] is not None:
            ax.plot(
                [x, x],
                [score["low"], score["high"]],
                color=theme.arms[arm],
                linewidth=2.0,
                solid_capstyle="round",
                zorder=3,
            )
            taken.append(_span_box(ax, x, score["low"], score["high"]))
        _dot(ax, theme, x, y, arm)
        taken.append(_point_box(ax, x, y))
    for arm in plotted:
        _place_label(ax, theme, xs[arm], arms[arm]["score"]["point"], _arm_label(arms, arm), taken)
    return fig


def _arm_label(arms: dict[str, Any], arm: str) -> str:
    return f"{arm} {score_text(arms[arm]['score']['point'])}"


# --- Supporting charts -----------------------------------------------------------------------


def _plot_area(fig: Figure, *, left: float = 0.17, right: float = 0.95, top: float = 0.78) -> Axes:
    return fig.add_axes((left, PLOT["bottom"], right - left, top - PLOT["bottom"]))


def _panels(fig: Figure, theme: Theme) -> list[Axes]:
    """Two side-by-side panels sharing the arm rows, for the dot charts."""
    panels: list[Axes] = []
    for k in range(2):
        ax = fig.add_axes((0.18 + k * 0.42, PLOT["bottom"], 0.34, 0.72 - PLOT["bottom"]))
        _style(ax, theme, grid_axis="x")
        ax.spines["left"].set_visible(False)
        ax.tick_params(axis="y", pad=12)  # clear of a marker sitting at 0
        panels.append(ax)
    return panels


def _arm_rows(ax: Axes, arms: Sequence[str], *, labelled: bool) -> None:
    ax.set_yticks(range(len(arms)), list(arms) if labelled else [""] * len(arms))
    ax.set_ylim(len(arms) - 0.5, -0.5)


def _unit_axis(ax: Axes, *, percent_ticks: bool) -> None:
    ax.set_xlim(0, 1)
    ax.xaxis.set_major_locator(FixedLocator([0, 0.25, 0.5, 0.75, 1.0]))
    ax.xaxis.set_major_formatter(
        PercentFormatter(1.0) if percent_ticks else FuncFormatter(_plain_tick)
    )


def recovery_chart(summary: dict[str, Any], theme: Theme) -> Figure | None:
    """Recovery rate by summary state for both search arms, with the search rate on each bar."""
    arms = summary["main"]["arms"]
    shown = [arm for arm in SEARCH_ARMS if arm in arms]
    if not shown:
        return None
    fig = _figure(
        theme,
        "Recovery by summary state",
        "Share answered correctly, by what the summary did with the answer, "
        "and the share that searched",
    )
    _legend_marks(fig, theme, [(arm, _bar_key(theme, arm)) for arm in shown])
    ax = _plot_area(fig, left=0.2, right=0.76, top=0.76)  # room for "100% · searched 100%"
    _style(ax, theme, grid_axis="x")
    height = 0.32
    rows: list[str] = []
    for i, state in enumerate(STATES):
        n = arms[shown[0]]["by_state"][state]["questions"]
        rows.append(f"{state}\n{n:,} questions")
        for j, arm in enumerate(shown):
            entry = arms[arm]["by_state"][state]
            y = i + (j - (len(shown) - 1) / 2) * (height + 0.04)
            rate = entry["recovery_rate"]
            ax.barh(y, rate or 0, height=height, color=theme.arms[arm], zorder=3)
            text = f"{percent(rate)} · searched {percent(entry['search_rate'])}"
            _value_label(ax, theme, rate or 0, y, text)
    ax.set_yticks(range(len(STATES)), rows)
    ax.set_ylim(len(STATES) - 0.5, -0.5)
    _unit_axis(ax, percent_ticks=True)
    ax.spines["left"].set_visible(False)
    _axis_label(ax, theme, x="Recovery rate")
    return fig


def _bar_key(theme: Theme, arm: str) -> dict[str, Any]:
    return {"marker": "s", "markersize": 10, "color": theme.arms[arm]}


def stale_trap_chart(summary: dict[str, Any], theme: Theme) -> Figure | None:
    """Stale-answer rate and trap rate by arm, with 95% intervals, side by side."""
    arms = summary["main"]["arms"]
    shown = [arm for arm in ARMS if arm in arms]
    if not shown:
        return None
    fig = _figure(
        theme,
        "Stale answers and traps by arm",
        "Among questions that offer a stale or a trap answer, the share where the reader gave "
        "it · bars are 95% intervals",
    )
    panels = (("stale_rate", "Stale-answer rate", "stale"), ("trap_rate", "Trap rate", "trapped"))
    for k, (ax, (key, title, count)) in enumerate(zip(_panels(fig, theme), panels, strict=True)):
        pools = {arms[arm][key]["questions"] for arm in shown}
        pool = f" · {pools.pop():,} questions" if len(pools) == 1 else ""
        ax.set_title(f"{title}{pool}", loc="left", fontsize=LABEL_SIZE, color=theme.ink, pad=10)
        for i, arm in enumerate(shown):
            est = arms[arm][key]
            if est["point"] is None:
                _value_label(ax, theme, 0, i, "n/a")
                continue
            if est["low"] is not None and est["high"] is not None:
                ax.plot(
                    [est["low"], est["high"]],
                    [i, i],
                    color=theme.arms[arm],
                    linewidth=2.0,
                    solid_capstyle="round",
                    zorder=3,
                )
            _dot(ax, theme, est["point"], i, arm, ring=1.0)
            text = f"{percent(est['point'])} ({est[count]}/{est['questions']})"
            end = max(est["point"], est["high"] or 0)
            if end > LABEL_FLIP:  # no room past the end: write it ahead of the interval
                _value_label(ax, theme, min(est["point"], est["low"] or 1), i, text, before=True)
            else:
                _value_label(ax, theme, end, i, text)
        _arm_rows(ax, shown, labelled=k == 0)
        _unit_axis(ax, percent_ticks=True)
    return fig


def cycles_chart(summary: dict[str, Any], theme: Theme) -> Figure | None:
    """Each arm's score at the first and last cycle asked, as a slope chart."""
    arms = summary["main"]["arms"]
    shown = [arm for arm in ARMS if arm in arms]
    asked = [{c["cycle"] for c in arms[arm]["by_cycle"]} for arm in shown]
    common = sorted(set.intersection(*asked)) if asked else []
    if len(common) < 2:
        return None
    cycles = [common[0], common[-1]]  # the first and last cycle every arm was asked at
    fig = _figure(
        theme,
        f"Score at cycle {cycles[0]} and cycle {cycles[1]}",
        f"Each arm's score on the questions asked after compaction cycle {cycles[0]} and after "
        f"cycle {cycles[1]}",
    )
    ax = _plot_area(fig, left=0.2, right=0.68, top=0.8)
    ax.set_facecolor("none")
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.set_xlim(-0.04, 1.04)
    ax.set_ylim(0, 1)
    ax.set_xticks([0, 1], [f"cycle {c}" for c in cycles])
    ax.set_yticks([])
    ax.tick_params(colors=theme.axis, labelcolor=theme.secondary, labelsize=LABEL_SIZE, length=0)
    for x in (0, 1):
        ax.axvline(x, color=theme.grid, linewidth=1.0, zorder=1)
    starts: dict[str, float] = {}
    ends: dict[str, float] = {}
    for arm in shown:
        by_cycle = {c["cycle"]: c["score"] for c in arms[arm]["by_cycle"]}
        starts[arm], ends[arm] = by_cycle[cycles[0]], by_cycle[cycles[1]]
        ax.plot([0, 1], [starts[arm], ends[arm]], color=theme.arms[arm], linewidth=2.0, zorder=3)
        _dot(ax, theme, 0, starts[arm], arm, size=8)
        _dot(ax, theme, 1, ends[arm], arm, size=8)
    _end_labels(ax, theme, ends, x=1, side="right")
    _end_labels(ax, theme, starts, x=0, side="left")
    return fig


def _spread(values: dict[str, float], gap: float) -> dict[str, float]:
    """Label heights at least `gap` apart and within [0, 1]. Labels that don't collide stay at
    their values; a run that does is centred on its values' mean."""
    groups = [[arm] for arm in sorted(values, key=values.__getitem__)]

    def bottom(group: list[str]) -> float:
        span = (len(group) - 1) * gap
        centre = sum(values[arm] for arm in group) / len(group)
        return min(max(centre - span / 2, 0.0), max(1.0 - span, 0.0))

    merged = True
    while merged:
        merged = False
        for i in range(len(groups) - 1):
            top = bottom(groups[i]) + (len(groups[i]) - 1) * gap
            if bottom(groups[i + 1]) - top < gap - 1e-12:
                groups[i : i + 2] = [groups[i] + groups[i + 1]]
                merged = True
                break
    return {arm: bottom(group) + k * gap for group in groups for k, arm in enumerate(group)}


def _end_labels(ax: Axes, theme: Theme, values: dict[str, float], *, x: float, side: str) -> None:
    """Labels beside the line ends, spread apart, with a short leader where one had to move."""
    spread = _spread(values, gap=0.055)
    dx = 0.07 if side == "right" else -0.07
    for arm, y in spread.items():
        text = f"{arm} {score_text(values[arm])}" if side == "right" else score_text(values[arm])
        ax.text(
            x + dx,
            y,
            text,
            ha="left" if side == "right" else "right",
            va="center",
            fontsize=LABEL_SIZE,
            color=theme.ink if side == "right" else theme.secondary,
            clip_on=False,
        )
        if abs(y - values[arm]) > 0.01:
            ax.plot(
                [x + dx * 0.3, x + dx * 0.85],
                [values[arm], y],
                color=theme.muted,
                linewidth=0.8,
                clip_on=False,
            )


def families_chart(summary: dict[str, Any], theme: Theme) -> Figure | None:
    """Every arm's score in every family, as a grid of dots sized by score."""
    arms = summary["main"]["arms"]
    shown = [arm for arm in ARMS if arm in arms]
    if not shown:
        return None
    fig = _figure(
        theme,
        "Score by family",
        "Each CompactBench family's mean score per arm · dot area is the score",
    )
    ax = _plot_area(fig, left=0.24, right=0.97, top=0.76)
    ax.set_facecolor("none")
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.set_xlim(-0.5, len(shown) - 0.5)
    ax.set_ylim(len(FAMILIES) - 0.5, -0.5)
    ax.set_xticks(range(len(shown)), shown)
    ax.xaxis.tick_top()
    ax.set_yticks(range(len(FAMILIES)), [family_name(f) for f in FAMILIES])
    ax.tick_params(colors=theme.axis, labelcolor=theme.secondary, labelsize=TICK_SIZE, length=0)
    largest = 15.0
    for j, arm in enumerate(shown):
        for i, family in enumerate(FAMILIES):
            entry = arms[arm]["by_family"][family]
            ax.plot(
                [j - 0.33],
                [i],
                marker="o",
                markersize=largest,
                color=theme.grid,
                linestyle="none",
                zorder=2,
            )
            text = "n/a"
            if entry["counted"]:
                value = entry["score"]
                text = score_text(value)
                if value > 0:
                    ax.plot(
                        [j - 0.33],
                        [i],
                        marker="o",
                        markersize=largest * math.sqrt(value),
                        color=theme.arms[arm],
                        markeredgewidth=0,
                        linestyle="none",
                        zorder=3,
                    )
            ax.text(j - 0.12, i, text, va="center", fontsize=TICK_SIZE, color=theme.ink)
    return fig


def second_model_chart(summary: dict[str, Any], theme: Theme) -> Figure | None:
    """The main model against the second model on the questions both answered."""
    shared = summary.get("shared_questions")
    second = summary.get("second_model")
    if not shared or not second:
        return None
    first_name, second_name = model_name(summary["main"]["model"]), model_name(second["model"])
    shown = [arm for arm in ARMS if arm in shared]
    counts = {shared[arm]["questions"] for arm in shown}
    n = f"{counts.pop():,} shared questions per arm" if len(counts) == 1 else "shared questions"
    fig = _figure(theme, f"{first_name} and {second_name}", f"Score and search rate on {n}")
    _legend_marks(
        fig,
        theme,
        [
            (first_name, {"marker": "o", "markersize": 8, "color": theme.ink}),
            (
                second_name,
                {
                    "marker": "o",
                    "markersize": 9.5,
                    "color": "none",
                    "markeredgecolor": theme.ink,
                    "markeredgewidth": 2.0,
                },
            ),
        ],
    )
    panels = (("score", "Score"), ("search_rate", "Search rate"))
    for k, (ax, (key, title)) in enumerate(zip(_panels(fig, theme), panels, strict=True)):
        ax.set_title(title, loc="left", fontsize=LABEL_SIZE, color=theme.ink, pad=10)
        for i, arm in enumerate(shown):
            a, b = shared[arm]["main"][key], shared[arm]["second_model"][key]
            if a is None or b is None:
                continue
            ax.plot([a, b], [i, i], color=theme.arms[arm], linewidth=2.0, zorder=2)
            ax.plot(
                [b],
                [i],
                marker="o",
                markersize=9.5,
                color=theme.page,
                markeredgecolor=theme.arms[arm],
                markeredgewidth=2.0,
                linestyle="none",
                zorder=3,
            )
            ax.plot(
                [a],
                [i],
                marker="o",
                markersize=7,
                color=theme.arms[arm],
                markeredgecolor=theme.page,
                markeredgewidth=1.0,
                linestyle="none",
                zorder=4,
            )
        _arm_rows(ax, shown, labelled=k == 0)
        _unit_axis(ax, percent_ticks=key == "search_rate")
    return fig


def flip_chart(summary: dict[str, Any], theme: Theme) -> Figure | None:
    """The share of questions whose summary state changed between the two `summary` runs."""
    flip = summary.get("flip")
    if not flip:
        return None
    fig = _figure(
        theme,
        "Answer flips between two summary runs",
        "Share of questions whose summary state changed when the summary arm ran again",
    )
    ax = _plot_area(fig, left=0.24, right=0.84, top=0.76)  # room for "100% (24/24)"
    _style(ax, theme, grid_axis="x")
    for i, family in enumerate(FAMILIES):
        entry = flip["by_family"][family]
        if entry["rate"] is None:
            _value_label(ax, theme, 0, i, "no questions", patch=True)
            continue
        ax.barh(i, entry["rate"], height=0.5, color=theme.arms["summary"], zorder=3)
        _value_label(
            ax,
            theme,
            entry["rate"],
            i,
            f"{percent(entry['rate'])} ({entry['flipped']}/{entry['questions']})",
            patch=True,
        )
    if flip["rate"] is not None:
        ax.axvline(flip["rate"], color=theme.muted, linewidth=1.2, linestyle=(0, (4, 3)), zorder=4)
        ax.annotate(
            f"all families {percent(flip['rate'])} ({flip['flipped']}/{flip['questions']})",
            (flip["rate"], 1.0),
            xycoords=("data", "axes fraction"),
            xytext=(0, 6),
            textcoords="offset points",
            ha="center",
            va="bottom",
            fontsize=TICK_SIZE,
            color=theme.ink,
            annotation_clip=False,
        )
    ax.set_yticks(range(len(FAMILIES)), [family_name(f) for f in FAMILIES])
    ax.set_ylim(len(FAMILIES) - 0.5, -0.5)
    top = max([e["rate"] or 0 for e in flip["by_family"].values()] + [flip["rate"] or 0])
    ax.set_xlim(0, max(0.25, min(1.0, top * 1.35)))
    ax.xaxis.set_major_formatter(PercentFormatter(1.0, decimals=0))
    ax.spines["left"].set_visible(False)
    _axis_label(ax, theme, x="Flip rate")
    return fig


ARM_WORDS = {
    "summary": "Summary",
    "summary-big": "4x summary",
    "search": "Summary + search",
    "search-nudged": "Search + nudge",
}
"""Plain names for the arms on the `three-models` axis, which the README shows before it explains
the arms. The alt text keeps the arm names."""


def three_models_chart(summary: dict[str, Any], theme: Theme) -> Figure | None:
    """Score per arm for each of the three models, on the questions all three answered."""
    shared = summary.get("shared_all")
    third = summary.get("third_model")
    second = summary.get("second_model")
    if not shared or not third or not second:
        return None
    runs = (
        ("main", summary["main"]["model"]),
        ("second_model", second["model"]),
        ("third_model", third["model"]),
    )
    shown = [arm for arm in ARMS if arm in shared]
    counts = {shared[arm]["questions"] for arm in shown}
    same = f"The same {counts.pop():,}" if len(counts) == 1 else "The same"
    fig = _figure(
        theme,
        "Search helps every model; a stronger model alone doesn't",
        f"{same} questions per arm, asked after the fifth compaction",
    )
    _legend_marks(
        fig,
        theme,
        [
            (model_name(model), {"marker": "s", "markersize": 8, "color": color})
            for (_, model), color in zip(runs, theme.models, strict=True)
        ],
    )
    ax = _plot_area(fig, left=PLOT["left"], right=0.95, top=0.78)
    _style(ax, theme)
    width = 0.26
    for i, arm in enumerate(shown):
        for j, ((key, _), color) in enumerate(zip(runs, theme.models, strict=True)):
            value = shared[arm][key]["score"]
            if value is None:
                continue
            x = i + (j - 1) * (width + 0.03)
            ax.bar(x, value, width=width, color=color, zorder=3)
            ax.annotate(
                score_text(value),
                (x, value),
                xytext=(0, 3),
                textcoords="offset points",
                ha="center",
                va="bottom",
                fontsize=TICK_SIZE,
                color=theme.ink,
                zorder=6,
            )
    ax.set_xticks(range(len(shown)), [ARM_WORDS.get(arm, arm) for arm in shown])
    ax.set_xlim(-0.55, len(shown) - 0.45)
    ax.set_ylim(0, 1.0)
    ax.yaxis.set_major_locator(FixedLocator([0, 0.25, 0.5, 0.75, 1.0]))
    ax.yaxis.set_major_formatter(FuncFormatter(_plain_tick))
    ax.spines["bottom"].set_visible(False)
    _axis_label(ax, theme, y="Score")
    return fig


# --- Command ---------------------------------------------------------------------------------

CHARTS: dict[str, Callable[[dict[str, Any], Theme], Figure | None]] = {
    "main": main_chart,
    "three-models": three_models_chart,
    "recovery-by-state": recovery_chart,
    "stale-and-trap": stale_trap_chart,
    "cycles": cycles_chart,
    "families": families_chart,
    "second-model": second_model_chart,
    "flip": flip_chart,
}
"""Every chart by its stable file-name stem."""


def render(summary: dict[str, Any], out_dir: Path) -> list[Path]:
    """Write every chart the summary has data for, in both themes and both formats."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    with matplotlib.rc_context(RC):
        for stem, draw in CHARTS.items():
            for theme in THEMES:
                fig = draw(summary, theme)
                svg = out_dir / f"{stem}-{theme.name}.svg"
                png = out_dir / f"{stem}-{theme.name}.png"
                if fig is None:
                    # An earlier run's chart would no longer match the summary.
                    svg.unlink(missing_ok=True)
                    png.unlink(missing_ok=True)
                    continue
                fig.savefig(svg, format="svg", transparent=True, metadata={"Date": None})
                fig.savefig(png, format="png", dpi=PNG_DPI, metadata={"Software": None})
                written += [svg, png]
    return written


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m backread_exp.charts", description=__doc__)
    parser.add_argument("--summary", type=Path, default=Path("results/summary.json"))
    parser.add_argument("--out", type=Path, default=Path("results/charts"))
    args = parser.parse_args(argv)
    summary = json.loads(args.summary.read_text(encoding="utf-8"))
    for path in render(summary, args.out):
        print(path)


if __name__ == "__main__":
    main()
