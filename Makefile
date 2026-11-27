UV ?= uv

# Fast offline checks. Runs before every push once `make hooks` has installed the hook.
ready:
	$(UV) run --frozen ruff check
	$(UV) run --frozen ruff format --check
	$(UV) run --frozen pyright
	$(UV) run --frozen pytest -q
	$(UV) run --frozen python scripts/check_plan_frozen.py

# Everything CI checks: ready, slower offline tests, and a check that `make report` leaves the
# committed tables, charts and REPORT.md unchanged and that README.md's numbers match them.
# Never makes a paid API call.
verify: ready
	$(UV) run --frozen pytest -q -m integration || [ $$? -eq 5 ]  # 5: no integration tests yet
	$(UV) run --frozen python scripts/check_report.py

# The whole offline suite: unit and integration tests, all against the fake model. No key needed.
test:
	$(UV) run --frozen pytest -q -m ""

# Prints expected tokens and dollars per arm for the core grid. Counts prompts with the free
# token-counting endpoint when credentials work, else from characters. Never makes a paid call.
estimate:
	$(UV) run --frozen python -m backread_exp estimate

# Regenerates the tables and charts from saved traces: the runs in results/runs/ into results/,
# the gallery when results/gallery-picks.json exists, and REPORT.md's generated blocks.
# `make report REPORT_RUNS=data/cache/offline/runs REPORT_OUT=data/cache/offline` reports the
# offline run and leaves REPORT.md alone.
REPORT_RUNS ?= results/runs
REPORT_OUT ?= results
report:
	$(UV) run --frozen python -m backread_exp report --runs $(REPORT_RUNS) --out $(REPORT_OUT)

# The whole pipeline on 2 cases with fake models: memories, runs, tables and charts, under the
# ignored data/cache/offline/. No key, no cost.
offline:
	$(UV) run --frozen python -m backread_exp offline

# Installs a git pre-push hook that runs `make ready`.
hooks:
	./scripts/install-pre-push.sh

.PHONY: ready verify test estimate report offline hooks
