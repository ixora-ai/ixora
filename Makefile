# Makefile — ergonomic wrappers around the test tiers.
#
# All targets use `uv run` so they work without an activated venv.
# The test DB is auto-created by tests/integration/conftest.py;
# `make reset-test-db` drops and re-creates it (escape hatch for schema drift).

.PHONY: help ruff mypy lint manifest manifest-check test test-unit test-integration test-http test-yaml test-cov test-cov-html reset-test-db

help:
	@echo "Quality targets:"
	@echo "  make ruff               - lint with ruff"
	@echo "  make mypy               - type-check with mypy"
	@echo "  make lint               - ruff + mypy (CI validate gate)"
	@echo "  make manifest           - regenerate app/config/deployments/manifest.json"
	@echo "  make manifest-check     - regenerate + fail if committed copy is stale (CI)"
	@echo ""
	@echo "Test targets:"
	@echo "  make test               - all tiers (requires Postgres for tier 2)"
	@echo "  make test-unit          - tier 1 only (pure unit tests, no infra)"
	@echo "  make test-http          - tier 3 only (FastAPI TestClient, no infra)"
	@echo "  make test-yaml          - YAML schema tests (no infra)"
	@echo "  make test-integration   - tier 2 (real Postgres + real MCP)"
	@echo "  make test-cov           - tier-1 coverage gate (fail-under 85%)"
	@echo "  make test-cov-html      - HTML coverage report (open htmlcov/index.html)"
	@echo "  make reset-test-db      - drop and re-create agentos_test"

ruff-format:
	uv run ruff format --check .

ruff:
	uv run ruff check .

mypy:
	uv run mypy . --config-file pyproject.toml

lint: ruff-format ruff mypy

manifest:
	uv run python -m app.registry

manifest-check:
	uv run python -m app.registry
	git diff --exit-code app/config/deployments/manifest.json

test:
	uv run pytest

test-unit:
	uv run pytest tests/unit

test-http:
	uv run pytest tests/http

test-yaml:
	uv run pytest tests/yaml

test-integration:
	uv run pytest tests/integration

test-cov:
	uv run pytest tests/unit tests/http --cov --cov-report=
	uv run coverage report \
		--include='app/registry.py,app/deployment.py,auth/encryption.py,auth/rate_limit.py,parse_mcp_tools.py,learning/_format.py,agents/utils/context/backend.py,agents/utils/context/registry.py,agents/utils/context/provider.py,agents/utils/context/factory.py,agents/utils/web_context.py' \
		--fail-under=85 \
		--show-missing

test-cov-html:
	uv run pytest tests/unit tests/http --cov --cov-report=html
	@echo "HTML coverage: open htmlcov/index.html"

reset-test-db:
	./scripts/reset_test_db.sh
