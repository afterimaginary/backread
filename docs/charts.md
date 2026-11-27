# Charts

`backread_exp.charts` draws every chart from `results/summary.json` alone, so a chart never disagrees with the tables.

```sh
uv run python -m backread_exp.charts [--summary results/summary.json] [--out results/charts]
```

## Files

Each chart is written four times as `<name>-<theme>.<format>`, with `light` and `dark` themes and `svg` and `png` formats. The names don't change, so links to them keep working.

| Name | Shows |
| --- | --- |
| `main` | Score against mean tokens per question (log scale) for `summary`, `summary-big`, `search` and `search-nudged`, with 95% intervals; `floor` and `ceiling` as dashed reference lines, labelled at the right edge with their tokens per question. Thin lines join `summary` to `summary-big`, and `summary` to `search` to `search-nudged`. The subtitle gives the model, cases and questions per arm |
| `recovery-by-state` | Recovery rate on *held*, *missing* and *misled* questions for both search arms, each bar labelled with the share that searched |
| `stale-and-trap` | Stale-answer rate and trap rate per arm, with 95% intervals and counts |
| `cycles` | Each arm's score at cycle 0 and cycle 4 (the first and last cycle every arm was asked at), as a slope chart |
| `families` | Each arm's score in each of the eight families, as a dot grid (dot area is the score) |
| `second-model` | The main model and the second model on their shared questions: score per arm, search rate for the search arms |
| `flip` | Flip rate between the two `summary` runs, by family, with the overall rate as a reference line |

`second-model` needs a second-model run and `flip` a second `summary` run; without them the command skips those charts and removes any earlier copies. `cycles` compares the first and last cycle every arm was asked at.

## Look

- **Fixed size and font.** Every chart is 8 × 5 inches: 576 × 360 pt as SVG, 1600 × 1000 px as PNG. Text is DejaVu Sans, which matplotlib ships, and SVG text is drawn as paths, so a chart looks the same on any machine. The same summary gives the same SVG bytes everywhere and the same PNG pixels; PNG files themselves are encoded differently on macOS and Linux, so `scripts/check_report.py` compares PNGs by pixel.
- **Themes.** Ink and backgrounds follow GitHub's light and dark pages. SVGs are transparent and PNGs are filled with the page colour.
- **Colour.** Arms that see the same 1,024-token memory (`summary`, `search`, `search-nudged`) are three steps of one blue, `summary-big` is orange, and `floor` and `ceiling` are grey. Every mark colour clears 3:1 against its page. The blues are ordered by contrast with the page, so `search-nudged` is the darkest blue on light and the lightest on dark. They differ in lightness, not hue, so every arm is named beside its mark, on the axis or in a legend, and colour never identifies an arm on its own. On the main, stale-and-trap and cycles charts, search arms are drawn as diamonds and the others as circles.

To show the main chart in a README with the theme the reader uses:

```html
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="results/charts/main-dark.svg">
  <img alt="Score against tokens per question, per arm" src="results/charts/main-light.svg">
</picture>
```
