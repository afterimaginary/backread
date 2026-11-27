UV ?= uv

# Fast offline checks. Runs before every push once `make hooks` has installed the hook.
ready:
	$(UV) run --frozen ruff check
	$(UV) run --frozen ruff format --check
	$(UV) run --frozen pyright
	$(UV) run --frozen pytest -q

# Everything CI checks: ready plus slower offline tests. Never makes a paid API call.
verify: ready
	$(UV) run --frozen pytest -q -m integration || [ $$? -eq 5 ]  # 5: no integration tests yet

# Installs a git pre-push hook that runs `make ready`.
hooks:
	./scripts/install-pre-push.sh

.PHONY: ready verify hooks
