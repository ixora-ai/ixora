# Makefile — ergonomic wrappers around the test tiers.
#
# All targets use `uv run` so they work without an activated venv.
# The test DB is auto-created by tests/integration/conftest.py;
# `make reset-test-db` drops and re-creates it (escape hatch for schema drift).

.PHONY: help ruff-format ruff mypy lint test test-unit test-integration test-http test-yaml examples test-live test-cov test-cov-html reset-test-db manifest manifest-check manifest-schema manifest-schema-check sync-env sync-env-check

help:
	@echo "Quality targets:"
	@echo "  make ruff               - lint with ruff"
	@echo "  make mypy               - type-check with mypy"
	@echo "  make ruff-format        - check formatting with ruff"
	@echo "  make lint               - ruff-format + ruff + mypy (CI validate gate)"
	@echo "  make manifest           - regenerate app/config/deployments/manifest.json"
	@echo "  make manifest-check     - regen + fail if manifest.json is stale (CI gate)"
	@echo "  make manifest-schema    - regenerate docs/schemas/{agent,team}-manifest.v3.schema.json"
	@echo "  make manifest-schema-check - regen + fail if the manifest schema is stale (CI gate)"
	@echo "  make sync-env           - regenerate example.env from config/ schema"
	@echo "  make sync-env-check     - regen + fail if example.env is stale"
	@echo ""
	@echo "Test targets:"
	@echo "  make test               - all tiers (requires Postgres for tier 2)"
	@echo "  make test-unit          - tier 1 only (pure unit tests, no infra)"
	@echo "  make test-http          - tier 3 only (FastAPI TestClient, no infra)"
	@echo "  make test-yaml          - YAML schema tests (no infra)"
	@echo "  make test-integration   - tier 2 (real Postgres)"
	@echo "  make test-live          - live Mapepire tier (needs DB2i_HOST/USER/PASS; auto-skips)"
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

test:
	uv run pytest

test-unit:
	uv run pytest tests/unit -n auto

test-http:
	uv run pytest tests/http -n auto

test-yaml:
	uv run pytest tests/yaml

# The example manifests live in their own repositories. The YAML tier and the
# ixora-tb demo test read them from .examples/ and skip when it is missing.
examples:
	@for repo in ibmi-examples cookbook; do \
	  if [ -d .examples/$$repo ]; then git -C .examples/$$repo pull --ff-only -q; \
	  else git clone -q --depth 1 https://github.com/ixora-ai/$$repo.git .examples/$$repo; fi; \
	done

# At most 4 workers: each one opens its own database and connection pools, and
# one per core on a large machine runs Postgres out of connections.
test-integration:
	uv run pytest tests/integration tests/registry -n 4

# Live tier: needs DB2i_HOST/DB2i_USER/DB2i_PASS in the environment (auto-skips otherwise).
test-live:
	uv run pytest tests/live -v

test-cov:
	uv run pytest tests/unit tests/tools -n auto --cov --cov-report=
	uv run coverage report \
		--include='vault/keyring.py,vault/redact.py,auth/rate_limit.py,parse_mcp_tools.py,learning/_format.py,agents/utils/context/registry.py,agents/utils/web_context.py,mapepire/pool.py,mapepire/connection.py,agents/tools/ibmi/preflight.py' \
		--fail-under=85 \
		--show-missing

test-cov-html:
	uv run pytest tests/unit tests/tools -n auto --cov --cov-report=html
	@echo "HTML coverage: open htmlcov/index.html"

reset-test-db:
	./scripts/reset_test_db.sh

# Regenerate the pack-catalog listing committed at
# app/config/deployments/manifest.json (CI checks it is current; the ixora CLI
# does not read it). Override the schema version with
# `make manifest MANIFEST_VERSION=N` (default: app.packs).
manifest:
	uv run python -m app.packs $(if $(MANIFEST_VERSION),--version $(MANIFEST_VERSION))

# CI gate: regenerate the manifest then fail if it doesn't match what's in
# git. Catches stale manifests before they end up baked into an image.
manifest-check: manifest
	git diff --exit-code app/config/deployments/manifest.json

# Regenerate the committed manifest JSON Schema (docs/schemas/) from the
# pydantic models in app/manifest/schema.py.
manifest-schema:
	uv run python -m app.manifest

# CI gate: regenerate the manifest schema then fail if it differs from git.
manifest-schema-check: manifest-schema
	git diff --exit-code docs/schemas/agent-manifest.v3.schema.json docs/schemas/team-manifest.v3.schema.json

# Regenerate example.env from the typed config/ schema. Edit fields in
# config/*.py, then run this to refresh the committed template.
sync-env:
	uv run python scripts/sync_env_example.py

# Regenerate example.env and fail if it differs from the committed
# version. Keeps the template aligned with config/settings.py.
sync-env-check: sync-env
	git diff --exit-code example.env
