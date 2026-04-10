---
title: "Consolidate environment config and gitignore local overrides"
labels: ["spring cleaning"]
---

## Problem

### 1. Committed override silently changes behavior

`docker-compose.override.yml` is committed to the repo and **automatically applies** on every `docker compose up`. It silently remaps API port 8000->8001 and disables the MCP healthcheck:

```yaml
services:
  agentos-api:
    ports:
      - "8001:8000"
  ibmi-mcp-server:
    healthcheck:
      test: ["CMD", "true"]
```

New developers won't understand why their API is on port 8001 instead of the documented 8000.

### 2. Environment files don't cross-reference

- `example.env` (root, 77 lines) -- comprehensive dev template
- `deploy/.env.example` (29 lines) -- minimal production template

Neither file points to the other, so developers may not know both exist.

## Task

1. `git mv docker-compose.override.yml docker-compose.override.example.yml`
2. Add `docker-compose.override.yml` to `.gitignore`
3. Add header comment to `docker-compose.override.example.yml`:
   ```yaml
   # Local overrides -- copy to docker-compose.override.yml for your machine.
   # This file is gitignored; the example is committed for reference.
   # Example: remap API port when 8000 is occupied, disable healthcheck for testing.
   ```
4. Add cross-reference to `example.env`:
   ```
   # For production deployment, see deploy/.env.example
   ```
5. Add cross-reference to `deploy/.env.example`:
   ```
   # For local development, see example.env in the repo root
   ```
6. Update `docs/docker-guide.md` to document the override pattern

## Files to modify

- `.gitignore` -- add `docker-compose.override.yml`
- `docker-compose.override.yml` -> `docker-compose.override.example.yml` (git mv)
- `example.env` -- add cross-reference comment
- `deploy/.env.example` -- add cross-reference comment
- `docs/docker-guide.md` -- document override workflow

## Acceptance criteria

- [ ] `docker-compose.override.yml` is in `.gitignore`
- [ ] `docker-compose.override.example.yml` exists as template
- [ ] `docker compose up -d` uses default port 8000 (no silent port remap)
- [ ] Both env files cross-reference each other
- [ ] Docs explain how to use local overrides

## Verification

```bash
# Verify override is gitignored
grep "docker-compose.override.yml" .gitignore

# Verify example exists
cat docker-compose.override.example.yml

# Verify cross-references
grep -n "deploy/.env.example" example.env
grep -n "example.env" deploy/.env.example

# Verify compose uses correct port
docker compose config | grep "8000:8000"

# Lint
uv run ruff check .
uv run mypy . --config-file pyproject.toml
```

## Risk

**Low** -- existing developers just `cp docker-compose.override.example.yml docker-compose.override.yml`.
