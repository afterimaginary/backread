#!/bin/sh
# Runs the report from the committed runs and fails if any generated file changed: the tables,
# charts, gallery and REPORT.md's generated blocks must match the saved traces. Needs no key.
set -eu
uv run --frozen python -m backread_exp report
generated="REPORT.md results/summary.json results/tables.md results/charts results/gallery.md"
# shellcheck disable=SC2086  # the paths are split on purpose
changed="$(git status --porcelain --untracked-files=all -- $generated)"
if [ -n "$changed" ]; then
  echo "check-report: make report changed generated files; commit them:" >&2
  echo "$changed" >&2
  exit 1
fi
echo "check-report: the generated files match the saved runs"
