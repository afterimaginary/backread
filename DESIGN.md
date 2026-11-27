# Design

lookback has no graphical interface. Its visible surfaces are the report, its chart and the command-line output.

## Report and chart

- One main chart answers the project's question at a glance: score per arm with 95% intervals, plus tokens per question.
- Colours are colour-blind safe and readable in light and dark GitHub themes. Arms that see the same memory share a hue family.
- Every figure is generated from saved traces by one command; none is edited by hand.

## Command-line output

- Plain text, no colour by default, small enough to paste into an agent's context.
- Every snippet carries a handle that `lookback get` accepts.
