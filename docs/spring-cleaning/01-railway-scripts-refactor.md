---
title: "Refactor Railway deployment scripts (merge + env sync)"
labels: ["spring cleaning"]
---

## Problem

`scripts/railway_up.sh` (10.7 KB) and `scripts/railway_multi_up.sh` (11.4 KB) are **95% identical** -- the only meaningful difference is setting `AGENTOS_APP=app.multi_main:app` for multi-instance mode. Bugs fixed in one must be manually replicated in the other.

Additionally, Ixora lacks a dedicated env sync script -- all env var management is baked into the provisioning script, making secret rotation require re-running the entire setup. The [agno-agi/dash](https://github.com/agno-agi/dash) project demonstrates a cleaner 3-script pattern: `railway_up.sh` (provision), `railway_env.sh` (env sync), `railway_redeploy.sh` (redeploy).

## Task

### 1. Merge scripts into single `railway_up.sh` with `--multi` flag

- Parse `--multi` in argument loop
- When set: `AGENTOS_APP=app.multi_main:app`, show "Multi-Instance Mode" in banner, show multi-instance endpoints in summary
- Default behavior unchanged (single-instance)

### 2. Create `scripts/railway_env.sh` (adopted from Dash pattern)

- Reads from `.env.production` (or `--file <path>`)
- Supports `--service <name>` to target specific Railway service (default: all Ixora services)
- Handles multiline values (PEM keys, certificates)
- Uses the `railway_name()` mapping from `railway_redeploy.sh` for consistent service name resolution
- Idempotent: safe to run repeatedly

### 3. Clean up

- Delete `scripts/railway_multi_up.sh`
- Update `docs/railway.md` to document the 3-script workflow:
  - `railway_up.sh [--multi]` -- first-time provisioning
  - `railway_env.sh` -- sync secrets/env vars post-deployment
  - `railway_redeploy.sh <service...>` -- rebuild/restart services

## Files to modify

- `scripts/railway_up.sh` -- add `--multi` flag, absorb multi_up.sh differences
- `scripts/railway_multi_up.sh` -- **delete**
- `scripts/railway_env.sh` -- **create** (new file)
- `docs/railway.md` -- update deployment workflow documentation

## Acceptance criteria

- [ ] `./scripts/railway_up.sh` behaves identically to current single-instance behavior
- [ ] `./scripts/railway_up.sh --multi` produces the same deployment as old `railway_multi_up.sh`
- [ ] `./scripts/railway_env.sh --file .env.production` syncs all vars to Railway services
- [ ] `./scripts/railway_env.sh --file .env.production --service api` syncs to API only
- [ ] No references to `railway_multi_up.sh` remain in codebase
- [ ] `docs/railway.md` documents the 3-script workflow

## Verification

```bash
# Check no references remain
grep -r "railway_multi_up" .

# Validate script syntax
bash -n scripts/railway_up.sh
bash -n scripts/railway_env.sh

# Lint and type check
uv run ruff check .
uv run mypy . --config-file pyproject.toml
```

## Risk

**Low** -- manually invoked scripts, easy to test. `railway_redeploy.sh` is already clean and stays as-is.
