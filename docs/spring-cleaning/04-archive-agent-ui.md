---
title: "Archive agent-ui frontend (superseded by carbon-ui)"
labels: ["spring cleaning"]
---

## Problem

Three frontends exist:
- **carbon-ui** (Next.js 16, IBM Carbon) -- PRIMARY, 55 components
- **agent-ui** (Next.js 15.5, shadcn/Tailwind) -- LEGACY, 111 components
- **system-ui** (Vite + React 19) -- admin-only, 8 components

`carbon-ui/README.md` explicitly states: *"carbon-ui is a complete rewrite of the original agent-ui."*

Evidence of duplication:
- **40+ identical component filenames** across both apps (ChatPage, SessionsPage, TracesPage, StudioPage, etc.)
- **Identical 350-line Zustand stores** (`store.ts`)
- **5 duplicate API modules** (`knowledge.ts`, `os.ts`, `routes.ts`, `traces.ts`, etc.)
- **Zero code sharing** between apps (no monorepo/workspaces)

`agent-ui` is:
- NOT in `compose.yaml` (only `carbon-ui` is a compose service)
- NOT in CI builds (`.github/workflows/docker-images.yml` builds `carbon-ui/Dockerfile` as `ixora-ui`)
- Has **dual lock files** (both `pnpm-lock.yaml` and `package-lock.json`)

## Task

1. `git mv agent-ui/ _archive/agent-ui/`
2. Update `.dockerignore` -- remove `agent-ui` entry if present
3. Update `carbon-ui/README.md` -- change comparison section to note that the original agent-ui is archived at `_archive/agent-ui/`
4. Grep for `agent-ui` references in docs and update:
   - `CONTRIBUTING.md`, `docs/` files
5. Do NOT delete -- preserve in `_archive/` (consistent with existing archive pattern for `_archive/agents/`, `_archive/teams/`, `_archive/workflows/`)

## Files to modify

- `agent-ui/` -> `_archive/agent-ui/` (git mv)
- `.dockerignore` -- update if needed
- `carbon-ui/README.md` -- update archive reference
- Any docs referencing `agent-ui`

## Acceptance criteria

- [ ] `agent-ui/` no longer at top level
- [ ] `_archive/agent-ui/` exists for reference
- [ ] `docker compose up -d` still works
- [ ] CI builds still work (CI builds carbon-ui, not agent-ui)
- [ ] No broken documentation links
- [ ] No dual lock files at top level

## Verification

```bash
# Verify agent-ui is gone from top level
ls agent-ui/ 2>&1  # Should fail

# Verify archive exists
ls _archive/agent-ui/package.json

# Verify compose still works
docker compose config --quiet

# Verify no broken references
grep -r "agent-ui" docs/ carbon-ui/README.md | grep -v "_archive"

# Lint
uv run ruff check .
uv run mypy . --config-file pyproject.toml
```

## Risk

**Low** -- agent-ui is not in compose.yaml, not in CI, not in any Python import path.
