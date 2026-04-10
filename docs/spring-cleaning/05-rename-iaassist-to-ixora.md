---
title: "Rename IAASSIST_ env vars to IXORA_ and fix branding"
labels: ["spring cleaning"]
---

## Problem

The product is "Ixora" but key env vars still use the old "IAASSIST" prefix (from the earlier "iAssist" name). Additionally, `scripts/validate.sh` and `scripts/format.sh` say "Agno Workspace" instead of "Ixora" and don't use `uv run` (violating CLAUDE.md conventions).

### IAASSIST_ references found

| File | Line | Reference |
|------|------|-----------|
| `app/main.py` | 53 | `os.environ.get("IAASSIST_DEPLOYMENT_CONFIG", ...)` |
| `app/multi_main.py` | 24 | `os.environ.get("IAASSIST_INSTANCES_CONFIG", ...)` |
| `compose.yaml` | 201 | `IAASSIST_INSTANCES_CONFIG` |
| `deploy/docker-compose.yml` | 96 | `IAASSIST_DEPLOYMENT_CONFIG` |
| `deploy/ixora.sh` | 213, 342 | `IAASSIST_DEPLOYMENT_CONFIG` |
| `docs/architecture.md` | 99 | documentation reference |
| `docs/deployment.md` | 16-17, 23 | documentation reference |
| `docs/railway.md` | 460 | documentation reference |

### Branding issues

| File | Line | Issue |
|------|------|-------|
| `scripts/validate.sh` | 8 | Says "Agno Workspace Validator", uses bare `ruff`/`mypy` |
| `scripts/format.sh` | 8 | Says "Agno Workspace Formatter", uses bare `ruff` |

## Task

### 1. Python code -- backward-compatible rename

Read `IXORA_DEPLOYMENT_CONFIG` first, fall back to `IAASSIST_DEPLOYMENT_CONFIG` with deprecation warning via `warnings.warn()`:
- `app/main.py:53`
- `app/multi_main.py:24`

### 2. Compose/deploy configs -- rename

- `compose.yaml:201` -- `IAASSIST_INSTANCES_CONFIG` -> `IXORA_INSTANCES_CONFIG`
- `deploy/docker-compose.yml:96` -- `IAASSIST_DEPLOYMENT_CONFIG` -> `IXORA_DEPLOYMENT_CONFIG`
- `deploy/ixora.sh:213,342` -- update references

### 3. Documentation -- update all references

- `docs/architecture.md:99`
- `docs/deployment.md:16-17,23`
- `docs/railway.md:460`

### 4. Scripts branding -- rename "Agno Workspace" to "Ixora" and use `uv run`

- `scripts/validate.sh` -- title + `uv run ruff check` / `uv run mypy`
- `scripts/format.sh` -- title + `uv run ruff format` / `uv run ruff check`

## Files to modify

- `app/main.py`, `app/multi_main.py` -- env var reads with backward compat
- `compose.yaml`, `deploy/docker-compose.yml`, `deploy/ixora.sh` -- env var names
- `docs/architecture.md`, `docs/deployment.md`, `docs/railway.md` -- documentation
- `scripts/validate.sh`, `scripts/format.sh` -- branding + uv run

## Acceptance criteria

- [ ] `IXORA_DEPLOYMENT_CONFIG` works as primary env var
- [ ] `IAASSIST_DEPLOYMENT_CONFIG` still works with deprecation warning in logs
- [ ] All docs reference `IXORA_*` prefix
- [ ] `scripts/validate.sh` says "Ixora" and uses `uv run`
- [ ] `scripts/format.sh` says "Ixora" and uses `uv run`
- [ ] `grep -r IAASSIST_ .` only returns backward compat code in `app/main.py` and `app/multi_main.py`

## Verification

```bash
# Check old prefix is gone (except backward compat)
grep -r "IAASSIST_" . --include="*.py" --include="*.yaml" --include="*.yml" --include="*.md" --include="*.sh" | grep -v "_archive" | grep -v ".project"

# Check branding
grep -r "Agno Workspace" scripts/

# Lint and type check
uv run ruff check .
uv run mypy . --config-file pyproject.toml
```

## Risk

**Medium** -- many files, but mechanical renaming. Backward compat fallback ensures zero breakage for existing deployments.
