---
phase: 04-cli-system-health-rd
plan: 03
type: execute
wave: 2
depends_on: [01]
files_modified:
  - compose.yaml
  - docs/cli-agents.md
autonomous: true
requirements: [SHELL-05, SHELL-06]
tags: [r-and-d, ibmi, docker, credentials]
must_haves:
  truths:
    - "`~/.ibmi/config.yaml` is mounted read-only into `agentos-api` at `/root/.ibmi`"
    - "Experimental feature flag `IXORA_ENABLE_EXPERIMENTAL=true` is set in `agentos-api` service env"
    - "Env var fallback chain (`IBMI_SYSTEM`, `IBMI_HOST`, `IBMI_USER`, `IBMI_PASS`) is wired through compose.yaml"
    - "A `docs/cli-agents.md` stub documents the resolution chain users follow"
    - "After `docker compose up -d agentos-api`, the container can `ls /root/.ibmi` IF the host has a config file"
    - "The `ibmi` binary installed in the container picks up the mounted config"
  artifacts:
    - path: "compose.yaml"
      provides: "Bind mount + env vars for CLI agent credential access"
      contains: "/root/.ibmi"
    - path: "docs/cli-agents.md"
      provides: "User-facing documentation of resolution chain + troubleshooting"
      contains: "IBMI_SYSTEM"
  key_links:
    - from: "compose.yaml (agentos-api service)"
      to: "host `~/.ibmi/config.yaml`"
      via: "bind mount, read_only: true"
      pattern: "\\.ibmi:/root/\\.ibmi"
    - from: "compose.yaml (agentos-api environment)"
      to: "IBMiCLITools (Plan 02)"
      via: "IBMI_SYSTEM env var read by `_run_cli`"
      pattern: "IBMI_SYSTEM"
---

<objective>
Make the `~/.ibmi/config.yaml` credential file available inside the `agentos-api` container via a read-only bind mount, and wire the env-var fallback chain (`IBMI_HOST`/`IBMI_USER`/`IBMI_PASS`/`IBMI_SYSTEM`) for headless contexts (CI, Railway, dev machines without a config file). Enable the `IXORA_ENABLE_EXPERIMENTAL=true` flag so Plan 05's experimental agent will actually load. Document the resolution chain so users know what to configure.

Purpose: Bridge the host's `ibmi` CLI credential model into the container where the experimental agent runs.
Output: Updated `compose.yaml` + new `docs/cli-agents.md`.

Requirements:
- **SHELL-05**: Mount `~/.ibmi/config.yaml` into `agentos-api` (read-only bind)
- **SHELL-06**: Env var fallback (`IBMI_HOST`/`IBMI_USER`/`IBMI_PASS`/`IBMI_SYSTEM`) for headless contexts
</objective>

<execution_context>
@$HOME/.claude/get-shit-done/workflows/execute-plan.md
@$HOME/.claude/get-shit-done/templates/summary.md
</execution_context>

<context>
@.planning/PROJECT.md
@.planning/ROADMAP.md
@.planning/STATE.md
@.planning/phases/04-cli-system-health-rd/04-CONTEXT.md
@.planning/phases/04-cli-system-health-rd/04-01-empirical-baseline-SUMMARY.md
@.planning/experiments/open-questions.md
@./CLAUDE.md
@compose.yaml
@.dockerignore

<interfaces>
<!-- Current agentos-api service shape (compose.yaml lines 90-143) -->

```yaml
agentos-api:
    container_name: agentos-api
    build:
      context: .
      dockerfile: Dockerfile
    image: ${IMAGE_NAME:-agno-agentos}:${IMAGE_TAG:-latest}
    command: uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
    restart: unless-stopped
    ports:
      - "8000:8000"
    volumes:
      - .:/app
      - agentos-data:/data
      - type: bind
        source: ${HOME}/.ixora/user_tools
        target: /data/user_tools
        bind:
          create_host_path: true
    env_file:
      - .env
    environment:
      DATA_DIR: /data
      RUNTIME_ENV: dev
      AGNO_DEBUG: "True"
      AUTH_ENABLED: "false"
      MCP_AUTH_MODE: "none"
      IBMI_HTTP_AUTH_ENABLED: "false"
      # ... db vars, service urls, EXA_API_KEY, etc ...
      IXORA_ENABLE_BUILDER: "true"
      DB2i_HOST: ${DB2i_HOST:-}
      DB2i_USER: ${DB2i_USER:-}
      DB2i_PASS: ${DB2i_PASS:-}
      DB2_PORT: ${DB2_PORT:-8076}
```
</interfaces>
</context>

<tasks>

<task type="auto" tdd="false">
  <name>Task 1: Add .ibmi bind mount + env fallback + experimental flag to compose.yaml</name>
  <files>compose.yaml</files>
  <read_first>
    - compose.yaml (current lines 90-143 — the `agentos-api` service block)
    - .planning/experiments/open-questions.md (Q3 empirical result — confirms whether mount works and env-var fallback works)
    - .planning/phases/04-cli-system-health-rd/04-CONTEXT.md (lines 89-114 — Docker integration block)
  </read_first>
  <action>
    Modify ONLY the `agentos-api` service block in `compose.yaml`. Do NOT touch other services (`ibmi-mcp-server`, `agentos-db`, `carbon-ui`, `system-ui`, `agentos-api-multi`, etc).

    **Step 1: Add bind mount to `agentos-api.volumes`** — insert a new bind entry AFTER the existing `${HOME}/.ixora/user_tools` block (which is currently the last volume entry before `env_file`):

    ```yaml
        volumes:
          - .:/app
          - agentos-data:/data
          - type: bind
            source: ${HOME}/.ixora/user_tools
            target: /data/user_tools
            bind:
              create_host_path: true
          # Phase 4 (SHELL-05): read-only mount of host ibmi CLI config for the
          # experimental System Health CLI agent. Never written, never copied.
          - type: bind
            source: ${HOME}/.ibmi
            target: /root/.ibmi
            read_only: true
            bind:
              create_host_path: true
    ```

    The `create_host_path: true` is important: on a fresh dev machine without `~/.ibmi/`, the compose daemon creates an empty directory rather than failing the container start. The env var fallback (Step 2) covers the empty-mount case.

    **Step 2: Add env vars to `agentos-api.environment`** — insert AFTER the existing `IXORA_ENABLE_BUILDER: "true"` line (currently line 132 per compose.yaml snapshot). Add these entries:

    ```yaml
          # Phase 4: Experimental CLI-based System Health agent
          IXORA_ENABLE_EXPERIMENTAL: "${IXORA_ENABLE_EXPERIMENTAL:-true}"
          # CLI agent credential fallback (SHELL-06): used when ~/.ibmi/config.yaml is
          # not mounted or when explicit override is needed. Precedence documented in
          # docs/cli-agents.md.
          IBMI_SYSTEM: "${IBMI_SYSTEM:-}"
          IBMI_HOST: "${IBMI_HOST:-}"
          IBMI_USER: "${IBMI_USER:-}"
          IBMI_PASS: "${IBMI_PASS:-}"
    ```

    Default `IXORA_ENABLE_EXPERIMENTAL` to `true` in compose but allow override via env so CI can disable it with `IXORA_ENABLE_EXPERIMENTAL=false`. Plan 05 relies on this var.

    **IMPORTANT — credential hygiene:** `IBMI_PASS: "${IBMI_PASS:-}"` means the value comes from the user's `.env` (already git-ignored) or the shell environment. Do NOT inline a literal password. The empty default is intentional — unset password means the `ibmi` CLI falls back to the mounted config.

    **Step 3: Do NOT modify the `agentos-api-multi` profile** (compose.yaml lines ~180-220). That service is for the `multi` profile and is out of scope for Phase 4.

    **Step 4: Validate the compose file:**
    ```bash
    docker compose config > /dev/null  # exits 0 if valid YAML + schema
    docker compose config | grep -A4 'agentos-api:' | head -20
    ```

    Then restart the service per CLAUDE.md rule #2:
    ```bash
    docker compose up -d agentos-api   # pick up volume change; restart alone won't re-mount
    ```

    `docker compose restart` does NOT pick up volume changes on most Docker engines — `up -d` is required for volume/mount adjustments. Use `up -d`, not `restart`.

    **Step 5: Smoke-test the mount:**
    ```bash
    docker compose exec agentos-api ls -la /root/.ibmi 2>&1 | head -5
    ```

    Expected outcomes:
    - If host has `~/.ibmi/config.yaml`: directory lists the file
    - If host has empty `~/.ibmi/` (create_host_path made it): directory is empty
    - If container not running: fix that first

    **Step 6: Smoke-test env var:**
    ```bash
    docker compose exec agentos-api env | grep -E '^(IXORA_ENABLE_EXPERIMENTAL|IBMI_SYSTEM|IBMI_HOST)'
    ```

    Expected: `IXORA_ENABLE_EXPERIMENTAL=true` is present; other vars may be empty (fine — fallback).
  </action>
  <verify>
    <automated>docker compose config > /dev/null && docker compose config | grep -q '/root/.ibmi' && docker compose config | grep -q 'IXORA_ENABLE_EXPERIMENTAL' && docker compose config | grep -q 'IBMI_SYSTEM'</automated>
  </verify>
  <acceptance_criteria>
    - `docker compose config > /dev/null` exits 0 (compose.yaml still valid)
    - `docker compose config | grep -q '/root/.ibmi'` exits 0 (mount present in resolved config)
    - `docker compose config | grep -q 'read_only: true'` exits 0 (OR `--read-only true` in resolved form — `docker compose config` may normalize either shape)
    - `docker compose config | grep -q 'IXORA_ENABLE_EXPERIMENTAL'` exits 0
    - `docker compose config | grep -q 'IBMI_SYSTEM'` exits 0
    - `docker compose config | grep -q 'IBMI_HOST'` exits 0
    - `docker compose config | grep -q 'IBMI_USER'` exits 0
    - `docker compose config | grep -q 'IBMI_PASS'` exits 0
    - `grep -nA1 'IBMI_PASS' compose.yaml | grep -v 'ashedivy\|password'` — no literal password in the file (grep output should not contain obvious credentials)
    - `docker compose exec agentos-api test -d /root/.ibmi` exits 0 (mount succeeded; dir exists even if empty)
    - `docker compose exec agentos-api env | grep 'IXORA_ENABLE_EXPERIMENTAL=true'` exits 0
  </acceptance_criteria>
  <done>
    `compose.yaml` has bind mount + env vars + experimental flag. `docker compose config` validates. Container is running with the new mount visible. No literal credentials in compose.yaml. Existing behavior (user_tools mount, DB2i vars, IXORA_ENABLE_BUILDER) unchanged.
  </done>
</task>

<task type="auto" tdd="false">
  <name>Task 2: Write docs/cli-agents.md documenting resolution chain</name>
  <files>docs/cli-agents.md</files>
  <read_first>
    - docs/ (directory listing — understand existing doc structure and style)
    - compose.yaml (AFTER Task 1 — use the actual volume + env block as the source of truth)
    - .planning/phases/04-cli-system-health-rd/04-CONTEXT.md (lines 108-114 — the resolution chain)
  </read_first>
  <action>
    Create a new file `docs/cli-agents.md`. Target length: 60-100 lines. Style: match existing `docs/*.md` (terse, dev-facing, no marketing tone).

    **Required sections (in order):**

    1. **Title + one-sentence purpose** — "How the experimental CLI-based agents (Phase 4 — `system-health-cli`) resolve IBM i credentials and target systems."

    2. **Overview** — 3-5 lines: "CLI agents wrap the `ibmi` binary via subprocess. They do NOT use `ConnectionsService`. Single-system model. Multi-user per-request auth stays MCP-only."

    3. **Credential resolution chain** — numbered list:
       ```
       1. Explicit `--system <name>` flag (passed via IBMiCLITools constructor)
       2. `IBMI_SYSTEM` env var (selects entry from mounted config)
       3. `default:` field in `~/.ibmi/config.yaml` (mounted at /root/.ibmi/config.yaml)
       4. Single-entry config file (if only one system, it's used)
       5. `IBMI_HOST` / `IBMI_USER` / `IBMI_PASS` env vars (legacy fallback for headless / CI)
       6. `DB2i_HOST` / `DB2i_USER` / `DB2i_PASS` env vars (MCP-era legacy; still honored by the CLI binary)
       ```

    4. **Docker integration** — show the exact bind mount block from compose.yaml (copy from Task 1). Explain: "Read-only by intent — container never writes to `~/.ibmi/`. If the host has no config file, `create_host_path: true` creates an empty directory and the env var fallback (step 5) is used."

    5. **Enabling the experimental agent** — show:
       ```
       # In compose.yaml (already defaulted)
       IXORA_ENABLE_EXPERIMENTAL=true docker compose up -d agentos-api

       # Or via CLI
       uv run python cli.py --agent system-health-cli
       ```

    6. **Troubleshooting** — table of common failures:
       | Symptom | Cause | Fix |
       |---------|-------|-----|
       | `ibmi: command not found` in container | CLI binary missing from image | v1.2+ hardening; currently expected if Dockerfile doesn't install it. Run from host until then. |
       | `/root/.ibmi: No such file or directory` | Host has no `~/.ibmi/` and `create_host_path` disabled | Create empty `~/.ibmi/` on host; rely on env var fallback |
       | Agent answers use wrong IBM i system | `IBMI_SYSTEM` not set, multiple systems in config | Set `IBMI_SYSTEM=dev` in `.env` |
       | Credential visible in logs | Env var echoed by startup script | Check `PRINT_ENV_ON_LOAD` — should NOT echo `IBMI_PASS`; filter or disable |

    7. **Security notes** — short bulleted list:
       - `~/.ibmi/config.yaml` contains plaintext credentials. Never commit it. `.gitignore` and `.dockerignore` block it (Plan 01).
       - Bind mount is `read_only: true`. Container cannot tamper with host credentials.
       - `IBMI_PASS` in env is a process-list leak surface. Prefer the mounted config.
       - This plan does NOT add a bridge from `ConnectionsService` to the CLI — that's permanent out-of-scope per PROJECT.md Key Decisions.

    **Length budget:** 60-100 lines. Not a full manual — enough for a developer to understand what's configured and how to troubleshoot.

    **No Python changes; no ruff/mypy needed.** This is a pure docs task.
  </action>
  <verify>
    <automated>test -f docs/cli-agents.md && grep -q 'IBMI_SYSTEM' docs/cli-agents.md && grep -q '/root/.ibmi' docs/cli-agents.md && grep -q 'IXORA_ENABLE_EXPERIMENTAL' docs/cli-agents.md && grep -q 'Troubleshooting' docs/cli-agents.md && [ $(wc -l < docs/cli-agents.md) -ge 30 ]</automated>
  </verify>
  <acceptance_criteria>
    - `test -f docs/cli-agents.md` exits 0
    - `grep -q 'IBMI_SYSTEM' docs/cli-agents.md` exits 0
    - `grep -q '/root/.ibmi' docs/cli-agents.md` exits 0
    - `grep -q 'IXORA_ENABLE_EXPERIMENTAL' docs/cli-agents.md` exits 0
    - `grep -q 'read_only' docs/cli-agents.md` exits 0 (security note present)
    - `grep -qi 'troubleshooting' docs/cli-agents.md` exits 0 (troubleshooting section present)
    - `grep -c '^[0-9]\. ' docs/cli-agents.md` returns 4 or more (resolution chain is numbered)
    - `wc -l < docs/cli-agents.md` returns a number between 30 and 150 (sanity check on length)
    - `grep -iE 'password.*[a-z0-9]{6,}|ashedivy|plaintext.*secret' docs/cli-agents.md` exits 1 (no literal credentials)
    - `grep -q 'ConnectionsService' docs/cli-agents.md` exits 0 (mentions the out-of-scope bridge)
  </acceptance_criteria>
  <done>
    `docs/cli-agents.md` exists, documents the 6-step resolution chain, explains the Docker integration, lists troubleshooting, notes security constraints. Length within 30-150 lines. No credentials.
  </done>
</task>

</tasks>

<threat_model>
## Trust Boundaries

| Boundary | Description |
|----------|-------------|
| Host `~/.ibmi/config.yaml` <-> container filesystem | Must be mounted read-only; container must not write to host credentials |
| Env var `IBMI_PASS` <-> container process list | Process env may appear in `docker inspect` / `ps e`; accept this for R&D but avoid echoing to logs |
| `compose.yaml` <-> git | Literal credentials must never appear in version control |

## STRIDE Threat Register

| Threat ID | Category | Component | Disposition | Mitigation Plan |
|-----------|----------|-----------|-------------|-----------------|
| T-04-03-01 | Tampering | Container writes to host `~/.ibmi/` | mitigate | Bind mount `read_only: true`. Grep check `docker compose config` must show read-only flag. |
| T-04-03-02 | Information Disclosure | `IBMI_PASS` literal in `compose.yaml` | mitigate | `${IBMI_PASS:-}` substitution only — reads from shell env or `.env` (gitignored). Grep check `compose.yaml` for literal `ashedivy` or other known test creds exits 1. |
| T-04-03-03 | Information Disclosure | `.env` committed with credentials | mitigate | `.env` already in `.gitignore` (line 43). No new attack surface introduced by this plan. |
| T-04-03-04 | Information Disclosure | `IBMI_PASS` echoed by `PRINT_ENV_ON_LOAD: True` startup (compose.yaml line 123) | mitigate | Document in `docs/cli-agents.md` troubleshooting table. v1.2+ hardening item to filter sensitive vars from the startup echo. Accepted for R&D phase. |
| T-04-03-05 | Information Disclosure | Docker image bakes `/root/.ibmi/` files | mitigate | `.dockerignore` includes `.ibmi/` + `config.yaml` + `token.json` (Plan 01 Task 2). Image build cannot accidentally include host config. |
| T-04-03-06 | Elevation of Privilege | Mounted config grants broader IBM i authority than the agent should have | accept | CLI uses the configured user's full IBM i identity. No ConnectionsService bridge in R&D phase. Documented in `docs/cli-agents.md` security notes. |
</threat_model>

<verification>
- `docker compose config` exits 0 (compose file still valid YAML + schema)
- Resolved config (`docker compose config`) shows the bind mount + env vars
- Container running with mount visible: `docker compose exec agentos-api test -d /root/.ibmi` exits 0
- `IXORA_ENABLE_EXPERIMENTAL=true` visible in container env
- `docs/cli-agents.md` exists and covers the 6 required sections
- No literal credentials in `compose.yaml` or `docs/cli-agents.md`
- `.gitignore` / `.dockerignore` (from Plan 01) still block credential files
</verification>

<success_criteria>
1. SHELL-05: `~/.ibmi/` mounted read-only at `/root/.ibmi` in `agentos-api` via `compose.yaml` bind entry
2. SHELL-06: `IBMI_HOST` / `IBMI_USER` / `IBMI_PASS` / `IBMI_SYSTEM` env vars wired through `agentos-api.environment`
3. `IXORA_ENABLE_EXPERIMENTAL=true` defaulted in compose (overridable via shell env) so Plan 05's agent will register
4. `docs/cli-agents.md` documents the 6-step resolution chain, Docker integration, troubleshooting, security notes
5. `docker compose config` passes; container restarts cleanly with `docker compose up -d agentos-api`
6. Zero literal credentials in committed files
</success_criteria>

<output>
After completion, create `.planning/phases/04-cli-system-health-rd/04-03-docker-config-integration-SUMMARY.md` documenting:
- Exact compose.yaml diff (volumes block + environment block)
- Smoke test output (mount visible, env var set)
- Whether Q3 empirical result changed any implementation detail from the plan
- Git commit touching `compose.yaml` + `docs/cli-agents.md`
</output>