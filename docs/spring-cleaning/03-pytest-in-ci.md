---
title: "Add pytest to CI validation workflow"
labels: ["spring cleaning"]
---

## Problem

18 test files exist in `tests/` but CI (`.github/workflows/validate.yml`) only runs `ruff format --check`, `ruff check`, and `mypy`. Tests covering tool YAML validation, deployment config correctness, auth logic, and structured outputs are never run automatically. Regressions can ship undetected.

Current CI pipeline:
1. `uv sync --extra dev`
2. `uv run ruff format --check .`
3. `uv run ruff check .`
4. `uv run mypy .`
5. **(missing: pytest)**

## Test inventory

| Test file | Focus | External deps? |
|-----------|-------|---------------|
| `test_tool_yaml.py` | Tool YAML schema validation | No |
| `test_deployment_config.py` | Deployment config parsing | No |
| `test_auth.py` | Auth service logic | No (mocked) |
| `test_multi_instance_config.py` | Multi-instance config | No |
| `test_structured_outputs.py` | Structured output validation | No |
| 11x `test_*.py` (tool-specific) | Individual tool YAML files | No |

## Task

1. Add pytest step to `.github/workflows/validate.yml` after mypy:
   ```yaml
   - name: Run tests
     run: uv run pytest tests/ -x -v --tb=short
   ```
2. Run `uv run pytest tests/ -x -v` locally first to verify no tests require external services
3. If any tests require DB/MCP/IBM i connections, add `@pytest.mark.integration` markers and exclude with `-m "not integration"` in CI
4. Optionally add `pytest-timeout` to dev deps for CI safety

## Files to modify

- `.github/workflows/validate.yml` -- add pytest step
- `tests/conftest.py` -- add markers if needed (only if tests fail without external services)

## Acceptance criteria

- [ ] CI runs pytest after mypy
- [ ] All unit tests pass in CI (no external service dependencies)
- [ ] Test failures block PR merges
- [ ] pytest output is visible in CI logs

## Verification

```bash
# Run locally first to confirm no external deps needed
uv run pytest tests/ -x -v

# Lint
uv run ruff check .
uv run mypy . --config-file pyproject.toml
```

## Risk

**Low** -- additive change. Worst case, a few tests need skip markers for CI.
