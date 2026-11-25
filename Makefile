# ABOUTME(en): Builds, launches and verifies the standalone local workbench.
# ABOUTME(en): The browser, API and durable worker share the launcher's loopback listener.

.PHONY: install-hooks doctor build-frontend run verify

install-hooks:
	@bash scripts/dev/install-hooks.sh

doctor:
	@bash scripts/dev/doctor.sh

build-frontend:
	@cd frontend && npm run build

run:
	@uv run --project backend python -m sustainability_desk.local_workbench $(ARGS)

verify:
	@uv run --project backend pytest -q backend/tests
	@cd frontend && npm test && npm run lint && npm run build
