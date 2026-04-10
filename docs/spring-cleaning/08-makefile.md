---
title: "Add Makefile for common developer workflows"
labels: ["spring cleaning"]
---

## Problem

Developer commands are scattered across `CLAUDE.md`, `scripts/validate.sh`, `scripts/format.sh`, and various docs. There's no single entry point for common operations. Every command requires remembering the `uv run` prefix and specific flags.

Commands currently documented in CLAUDE.md:
- `uv run ruff check .` -- lint
- `uv run mypy . --config-file pyproject.toml` -- type check
- `./scripts/format.sh` -- auto-format
- `docker compose up -d` -- start stack
- `docker compose restart agentos-api` -- pick up code changes
- `docker compose down` -- stop all
- `uv run python parse_mcp_tools.py` -- regenerate toolsets.json

## Task

1. Create `Makefile` at repo root:

```makefile
.PHONY: lint typecheck fmt test tools up restart down validate

lint:
	uv run ruff check .

typecheck:
	uv run mypy . --config-file pyproject.toml

fmt:
	uv run ruff format .
	uv run ruff check --select I --fix .

test:
	uv run pytest tests/ -x -v

tools:
	uv run python parse_mcp_tools.py

up:
	docker compose up -d

restart:
	docker compose restart agentos-api

down:
	docker compose down

validate: lint typecheck test
```

2. Update `CLAUDE.md` to reference `make` targets alongside raw commands
3. Update `CONTRIBUTING.md` quick start section

## Files to create/modify

- `Makefile` -- **create** (new file)
- `CLAUDE.md` -- add make references
- `CONTRIBUTING.md` -- add make references

## Acceptance criteria

- [ ] `make lint` runs ruff check
- [ ] `make typecheck` runs mypy
- [ ] `make fmt` formats code
- [ ] `make test` runs pytest
- [ ] `make validate` runs lint + typecheck + test in sequence
- [ ] `make up`, `make restart`, `make down` manage Docker
- [ ] `make tools` regenerates toolsets.json
- [ ] `CLAUDE.md` and `CONTRIBUTING.md` reference the Makefile

## Verification

```bash
# Test each target
make lint
make typecheck
make test
make validate

# Lint
uv run ruff check .
uv run mypy . --config-file pyproject.toml
```

## Risk

**Low** -- purely additive, no existing behavior changes. Make is preinstalled everywhere.
