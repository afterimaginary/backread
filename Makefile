UV ?= uv

# Fast offline checks. Runs before every push once `make hooks` has installed the hook.
ready:
	$(UV) run --frozen ruff check
	$(UV) run --frozen ruff format --check
	$(UV) run --frozen pyright
	$(UV) run --frozen pytest -q
	$(UV) run --frozen python scripts/check_plan_frozen.py

# Everything CI checks: ready plus slower offline tests. Never makes a paid API call.
verify: ready
	$(UV) run --frozen pytest -q -m integration || [ $$? -eq 5 ]  # 5: no integration tests yet

# The whole offline suite: unit and integration tests, all against the fake model. No key needed.
test:
	$(UV) run --frozen pytest -q -m ""

# Prints expected tokens and dollars per arm for the core grid. Counts prompts with the free
# token-counting endpoint when credentials work, else from characters. Never makes a paid call.
estimate:
	$(UV) run --frozen python -m backread_exp estimate

# Regenerates every number, table and chart in the report from saved traces. Stub until the analysis lands.
report:
	@echo "report: nothing to report yet"

# Installs a git pre-push hook that runs `make ready`.
hooks:
	./scripts/install-pre-push.sh

.PHONY: ready verify test estimate report hooks
