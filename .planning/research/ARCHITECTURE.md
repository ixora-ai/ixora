# Architecture Research — v1.1 Agent Design Experimentation

**Domain:** Agent design experimentation infrastructure (dual-architecture coexistence)
**Researched:** 2026-04-13
**Confidence:** HIGH (Agno/existing Ixora patterns), MEDIUM (harness placement tradeoffs), LOW (untested hot-reload assumptions)

---

## TL;DR — What to Build and Why

The v1.1 milestone's primary risk is **baking in premature commitment** to one architecture.
The answer is **additive, not replacement**:

1. A **parallel agent module** (`agents/experimental/system_health_cli.py`) that lives next to the existing `agents/system_health.py` — same registry machinery, different `AGENT_ID` so both load side-by-side.
2. A **harness script** (`scripts/harness/compare.py`) invoked via `uv run python -m scripts.harness.compare --question "..." --variants mcp,cli` — zero new infrastructure, pure Python, no container changes needed.
3. A **CLI config bootstrap** (Docker bind mount of `~/.ibmi/config.yaml` into `agentos-api` + env-var fallback) that the existing `IBMiCLITools` already consumes via subprocess.
4. **Skill files reuse the existing `LocalSkills` infrastructure** (already in place for `system_health_agent`). The new variant points at `.agents/skills/health-check-sql/` while the old variant keeps pointing at `.agents/skills/health-check/`. Zero Agno changes.
5. **No `toolsets.json` cleanup, no `filtered_mcp_tools` deletion, no MCP retirement.** v1.1 is exclusively additive.

Build order is dictated by what unblocks the next thing: **CLI config wiring → IBMiShell expansion → skill authoring → variant agent → harness → experiments**.

---

## 1. Dual-Architecture Coexistence

### 1.1 The constraint

Both variants must run:
- Against the **same `agentos-api` container** (no forking the service)
- Registered in the **same `app/registry.py`** (no duplicate registry machinery)
- Selectable by **config, not code** (`full.yaml` includes both; `experiment.yaml` includes only the new one)
- Sharing **shared blocks** (`GUARDRAILS`, `FORMATTING`, `LEARNING`) so instruction drift is impossible

### 1.2 Pattern: Module-level parallelism via distinct AGENT_IDs

The registry already supports this cleanly. The AGENT_ID extraction is AST-based — each module declares exactly one `AGENT_ID = "..."` literal. So **two modules = two agents**, auto-discovered.

**Proposed layout:**

```
agents/
├── system_health.py                  # existing   AGENT_ID = "ibmi-system-health"
├── experimental/                     # NEW — gated, opt-in
│   ├── __init__.py
│   └── system_health_cli.py          # new        AGENT_ID = "ibmi-system-health-cli"
```

**Registry change** (`app/registry.py`):

```python
# Conditionally add experimental agents (local Docker / explicit opt-in only)
if _getenv("IXORA_ENABLE_EXPERIMENTAL"):
    _STANDALONE_AGENT_MODULES += (
        ("agents.experimental.system_health_cli", "system_health_cli_agent"),
    )
```

This mirrors the existing `IXORA_ENABLE_BUILDER` gate for `agents.agent_builder` (`app/registry.py:130-133`) — **no new registry machinery**, just a second feature flag. The existing AST extractor in `_extract_string_constant`, the existing `_STANDALONE_AGENT_MODULES` tuple, and the existing dependency graph all work unchanged.

**Why not a single module with two exports?** The AST extractor walks module-level `Assign` nodes and matches the single literal `AGENT_ID`. Two IDs in one file would require hand-wiring `_AGENT_WITH_EXPLICIT_KEY`. Distinct modules is simpler and keeps the "one agent, one file" norm from `docs/agents.md`.

### 1.3 Pattern: Shared vs. variant-specific skills

Skills are directory-scoped today. The existing `system_health_agent` loads:

```python
HEALTH_SKILLS = ["health-check"]
skills = Skills(loaders=[LocalSkills(str(SKILLS_DIR / skill_name)) for skill_name in HEALTH_SKILLS])
```

`SKILLS_DIR` = `.agents/skills/` (already shared across agents — `security`, `text2sql`, and `system_health` all read from it). The natural v1.1 pattern:

```
.agents/skills/
├── health-check/                     # existing — tool-name dispatch, MCP-based
│   └── SKILL.md                      # references `system_status`, `memory_pools`...
└── health-check-sql/                 # NEW — SQL-pattern variant
    ├── SKILL.md                      # inline SQL: `SELECT * FROM QSYS2.SYSTEM_STATUS(...)`
    └── references/
        ├── severity-thresholds.md    # shared thresholds (copy from existing skill)
        ├── sql-gotchas.md            # TR-level columns, RESET_STATISTICS semantics
        └── parameter-patterns.md     # joblog_info, system_value_lookup template args
```

Both directories conform to the **Agent Skills open spec** (`name`, `description`, Markdown body, optional `references/` and `scripts/`). The existing `.agents/skills/health-check/SKILL.md` already matches this format — Agno's `LocalSkills` implementation parses YAML frontmatter + body and discovers `references/` automatically. **Zero Agno changes needed.**

**When to split vs. reuse:**

| Scenario | Decision |
|----------|----------|
| MCP variant calls `system_status` tool; CLI variant writes raw SQL | Split — procedural knowledge differs |
| Severity thresholds (CPU > 90% = Critical) | Extract to `references/severity-thresholds.md` — shared by both |
| Interpretation logic (how to present findings) | Shared — can live in either main SKILL.md or a reference |

**Rule of thumb:** If "what tool to call" changes, the skill splits. If only "what do I do with the answer," stay unified and reference shared material.

### 1.4 Pattern: Routing to variant — config, not headers

| Option | Pros | Cons | Verdict |
|--------|------|------|---------|
| Request header (`X-Ixora-Variant: cli`) | Runtime switch, same session | Needs middleware; team routing uses DESCRIPTION field and would get confused | **Reject** — premature infra |
| **Different AGENT_IDs in registry** | Zero middleware; harness/CLI/UI pick explicitly | Choice at invocation time | **Recommended** — simplest |
| Deployment YAML switch | Clean separation | Container restart to flip | Good for v1.2+, overkill for v1.1 |

**Recommended flow:**
- Both agents always loaded locally (`IXORA_ENABLE_EXPERIMENTAL=true` in compose).
- UI and team default to the **MCP variant** (`ibmi-system-health`).
- Harness script and `cli.py --agent system-health-cli` target the experimental variant explicitly.
- Team routing (`teams/ibmi_team.py`) deliberately **does not** add the CLI variant — experimentation does not go through team coordination yet. This keeps team routing unaffected during v1.1.

### 1.5 Why `Agent.deep_copy()` is the wrong tool here

`deep_copy` is used in every existing agent's team-member variant (`system_health_team_member = system_health_agent.deep_copy(update={...})`). Reading `.venv/lib/python3.13/site-packages/agno/agent/_utils.py:112`:

- Inspects `__init__` params, copies dataclass fields.
- **Shares MCP tools by reference** (not copy) to preserve connection pools (`_utils.py:168-193`).
- **Shares `db`, `model`, etc. by reference** (heavy resources).

**Why it fails for A/B variants:**
- Both copies share the same `AGENT_ID` until you null it — blocks registry insertion.
- Tools are shared by reference, so "swap the tool set" means post-hoc surgery.
- The patched `_patched_deep_copy` in `app/_patch_agno_deep_copy.py` only fixes a `Team` bug, not variant support.
- Design intent is per-request / per-team cheap derivation with a model swap — **not architecture forking**.

**Use distinct modules instead.** `deep_copy` stays in its lane (team members, lighter model).

---

## 2. Harness Placement

### 2.1 Decision matrix

| Option | Iteration speed | Setup cost | Shareable results | Integration with Agno | Verdict |
|--------|----------------|------------|-------------------|-----------------------|---------|
| **Standalone script in `scripts/`** | Fast — `uv run` instantly | Minimal — pure Python | Easy — writes JSON/markdown artifacts | Direct — imports agent modules | **Primary** |
| AgentOS endpoint (`POST /experiments/compare`) | Slow — restart per code change | High — route, auth, schema | Server-side storage | Overengineered for v1.1 | Defer to v1.2+ |
| `cli.py` extension (`cli.py compare ...`) | Fast after wiring | Medium — arg parsing | Terminal only | Already uses `MCP_URL` override | Good secondary |
| Jupyter notebook | Fast — cell re-exec | Low | Good — notebook = report | Same as standalone | Optional add-on |

**Recommendation: Standalone script is primary; `cli.py` integration is secondary.**

User's stated priority: *"anything we can do early on to set me up for fast iteration is priority 1."* A script has:
- **Zero restart cost** (runs on host venv against `localhost:3010` MCP, same as `cli.py` does today — see `cli.py:16`).
- **Zero FastAPI overhead** — no route, no auth, no schema.
- **Direct Python imports** of agent modules (same mechanism as `cli.py:load_agent`).
- **Trivial artifact output** (`.planning/experiments/YYYY-MM-DD--question-slug/`).
- **Jupyter layered on later** without disruption.

AgentOS endpoint comes **after** the pattern is proven. Building it now means building auth, error handling, schema validation, and streaming before we know what questions the harness needs to answer.

### 2.2 Recommended script structure

```
scripts/harness/
├── __init__.py
├── compare.py            # Entry: uv run python -m scripts.harness.compare ...
├── runner.py             # Async agent invocation (isolated sessions)
├── trace.py              # Tool-call extraction from Agno RunOutput
├── diff.py               # SQL diff, token diff, side-by-side rendering
└── store.py              # Writes artifacts to .planning/experiments/
```

**Core loop (conceptual):**

```python
# scripts/harness/compare.py
async def run_variant(spec: VariantSpec, question: str, session_id: str) -> Trace:
    agent = load_agent(spec.agent_key)                # reuses cli.py's load_agent
    run = await agent.arun(question, session_id=session_id, stream=False)
    return Trace(
        variant=spec.name,
        question=question,
        answer=run.content,
        tool_calls=[tc.to_dict() for tc in run.tool_calls or []],
        input_tokens=run.metrics.input_tokens if run.metrics else None,
        output_tokens=run.metrics.output_tokens if run.metrics else None,
        duration_ms=run.metrics.duration_ms if run.metrics else None,
    )

async def main(question: str, variants: list[str]) -> None:
    traces = await asyncio.gather(*(
        run_variant(VARIANTS[v], question, uuid4().hex) for v in variants
    ))
    report = render_side_by_side(traces)
    store_artifact(report, question, traces)
```

**Key properties:**
- **Isolated sessions per variant** — distinct `session_id` so history doesn't leak between runs.
- **No shared state** — each variant instantiates fresh from its module.
- **Markdown + JSON output** — `.planning/experiments/2026-04-13--cpu-check/report.md` for humans, `traces.json` for machine-readable diffs.
- **Metrics captured** — token count, tool calls, duration, answer — matches the milestone goal ("compare tool calls / SQL / tokens / answer quality").

### 2.3 Why not Braintrust / Promptfoo / DeepEval?

Those are excellent *production eval* frameworks. For **internal experimentation during architecture discovery**, they're overhead:
- Require account creation or API keys
- Impose a schema for datasets, scorers, trials
- Add a network round-trip per run
- Encode assumptions about what "good" means (we don't know yet)

A 150-line Python script gives everything v1.1 needs — diffable markdown, preserved raw traces, per-question artifacts. Migrating to Promptfoo/Braintrust is a v1.2+ move after the pattern stabilizes.

---

## 3. Skill Loading Architecture

### 3.1 Verdict: Use existing Agno `LocalSkills`, no custom loader

Verified by reading the source:

- `.venv/lib/python3.13/site-packages/agno/skills/loaders/local.py` — `LocalSkills` reads SKILL.md with YAML frontmatter, parses references, discovers scripts, validates against the Agent Skills spec.
- `.venv/lib/python3.13/site-packages/agno/skills/agent_skills.py` — `Skills` exposes `reload()` (clears `_skills` dict, re-runs loaders). Generates the `<skills_system>` XML block that exposes skill metadata to the system prompt (~100 tokens per skill). Provides `get_skill_instructions`, `get_skill_reference`, `get_skill_script` as Function tools for progressive loading.
- Frontmatter fields supported: `name`, `description`, `license`, `compatibility`, `metadata`, `allowed-tools` — matches the open [Agent Skills spec](https://agentskills.io/specification) verbatim.

**Implication for v1.1:** Write `health-check-sql/SKILL.md` using the existing format. Point `LocalSkills` at the new directory. **Done.** No Python changes beyond adding the skill name to the new agent module's `HEALTH_SKILLS` list.

### 3.2 File format — Markdown with YAML frontmatter

**Use Markdown (not YAML-only or Python classes)** because:

1. **Markdown is the model's native format** — LLMs parse prose better than structured configs when reasoning about procedures.
2. **Matches the Agent Skills open spec** — future-proofs if we adopt portable skill packages.
3. **Agno's `LocalSkills` already reads it** — no custom loader.
4. **Diffable in code review** — side-by-side review of two variants is natural.

**What about the 177 YAML tool files?** Those stay as source material. `tools/*.yaml` is the input to skill authoring, not the skill format. The SQL + description from a YAML tool **become a section of a SKILL.md file**.

### 3.3 Loading mechanism — on init (current) vs. per-request (future)

**Current:** Skills load once when `Agent` is constructed during `create_agent_os`. Pattern confirmed in `agents/system_health.py:95-97`:

```python
skills = Skills(loaders=[LocalSkills(str(SKILLS_DIR / skill_name)) for skill_name in HEALTH_SKILLS])
# ... baked into Agent(...) at module load time
```

**Can we hot-reload without restarting the container?**

- `Skills.reload()` exists (`agent_skills.py:52`) — clears `_skills`, re-runs loaders.
- **CONFIDENCE: LOW.** The agent's system prompt is built each run. Whether `Skills.reload()` propagates cleanly to the next `agent.arun(...)` without rebinding `agent.skills` is untested. The `<skills_system>` snippet is generated per-run by `get_system_prompt_snippet()`, which reads `self._skills`, so **in theory** a reload picks up new content on the next run. In practice, verify before relying on it.

**Practical v1.1 answer:**

- **During authoring:** edit SKILL.md, restart container. Same workflow as Python edits (documented in `CLAUDE.md`).
- **Nice-to-have:** a `POST /debug/skills/reload` endpoint (10-line FastAPI route) for interactive iteration — **build only if the container-restart cycle becomes a bottleneck**. Measure first.

Container restart is ~5s with the existing dev compose. Optimization comes after friction is measured, not before.

### 3.4 Namespacing — shared library with per-agent selection (status quo)

Current:
- `.agents/skills/` is one flat shared library (27 skill directories today).
- Each agent picks its subset via `HEALTH_SKILLS = [...]` / `TEXT2SQL_SKILLS = [...]`.
- Multiple agents can load the same skill (e.g., `sql-error-diagnosis` is shared).

**Keep this pattern.** It already supports variant agents without modification:

```python
# agents/experimental/system_health_cli.py
HEALTH_SQL_SKILLS = ["health-check-sql"]   # new variant

# agents/system_health.py  (unchanged)
HEALTH_SKILLS = ["health-check"]           # existing
```

### 3.5 How v1.1's approach differs from v1.0's skill concept

v1.0's canonical `docs/AGENT_DESIGN.md:287-297` treats skills as: *"HOW to combine tools into workflows — procedural recipes, investigation loops."* The existing `.agents/skills/health-check/SKILL.md:16-24` literally maps questions to **tool names** (`system_status`, `memory_pools`).

Issue #87 proposes skills as: *"Procedural IBM i knowledge — SQL patterns, severity thresholds, investigation steps"* — keyed off **SQL**, not tool names.

**Both patterns are valid under the existing Agno `Skills` machinery.** The v1.1 experiment is about proving which pattern yields better agent quality. The file format, loader, and Agent API are unchanged. v1.1 does **not** rewrite `AGENT_DESIGN.md` — that's a v1.2+ decision once evidence is in.

---

## 4. Tool Audit Integration (System Health Only)

### 4.1 Minimal audit scope

Full milestone goal ("demote 177 tools to skills") is **explicitly deferred to v1.2+** per `.planning/PROJECT.md:52-55`. For v1.1, audit is scoped to System Health: **13 tools across 2 toolsets**:

- `tools/performance.yaml` (11): `system_status`, `system_activity`, `remote_connections`, `memory_pools`, `temp_storage_buckets`, `unnamed_temp_storage`, `http_server`, `system_values`, `collection_services`, `collection_categories`, `active_job_info`
- `tools/daily-health.yaml` (2): `joblog_info`, `system_value_lookup`

### 4.2 Classification framework

| Classification | Criteria | v1.1 Action |
|----------------|----------|-------------|
| **Skill** | SQL is the main value; tool wraps a single SELECT; description encodes procedural knowledge | Extract SQL + description into `health-check-sql/SKILL.md` or a reference |
| **Primitive** | Used across many domains; wraps generic access (introspection, execution, validation); not tied to a specific investigation | Keep as an IBMiShell primitive in `IBMiCLITools` |
| **Retire** | Redundant, superseded, unused | Remove from CLI variant's scope (but **keep in `tools/*.yaml`** for v1.0 agents) |

**Expected distribution for System Health's 13 tools (hypothesis — validate in step B1):**

| Classification | Tools | Rationale |
|---|---|---|
| **Skill (SQL pattern)** | `system_status`, `system_activity`, `memory_pools`, `temp_storage_buckets`, `unnamed_temp_storage`, `http_server`, `remote_connections`, `collection_services`, `collection_categories`, `active_job_info` | All are single-statement reads against QSYS2 services. The `description` field is already procedural knowledge ready to move. |
| **Skill with parameters** | `joblog_info`, `system_value_lookup` | Parameterized SELECTs. Parameters become template variables in SKILL.md. |
| **Skill with interpretation** | `system_values` | Numeric system value lookup + severity interpretation. |
| **Retire** | (none yet) | No obvious duplicates in this toolset. |
| **Primitive (added NEW)** | `run_sql`, `run_cl`, `run_pase`, `discover_services`, `validate_sql`, `describe` | Added to IBMiShell — universal access. Not extracted from the 13 — **added new**. |

**None of System Health's 13 tools become primitives.** They're all SQL-pattern skills under this framework. The primitives (`run_cl`, `run_pase`, `discover_services`, etc.) are **additions** to `IBMiCLITools`, not extractions from the 13.

### 4.3 Extraction workflow — from YAML tool to skill section

**Input** (`tools/performance.yaml:10-22` — `system_status`):

```yaml
system_status:
  source: ibmi-system
  description: |
    First-call system health check. Returns CPU utilization (total,
    interactive, batch, database), main storage size and usage, system
    ASP capacity, active job counts, and temporary storage consumption.
    Use as the starting point before drilling into memory_pools or
    active_job_info for specifics...
  parameters: []
  statement: |
    SELECT * FROM TABLE(QSYS2.SYSTEM_STATUS(RESET_STATISTICS=>'YES',DETAILED_INFO=>'ALL')) X
```

**Output** (section in `health-check-sql/SKILL.md`):

~~~markdown
## Step 1 — Get the overall picture

First-call system health check. Returns CPU utilization (total, interactive,
batch, database), main storage, system ASP, job counts, temp storage.

```sql
SELECT * FROM TABLE(QSYS2.SYSTEM_STATUS(
    RESET_STATISTICS => 'YES',
    DETAILED_INFO    => 'ALL'
))
```

**Gotcha:** `RESET_STATISTICS=>'YES'` means values are a snapshot from the
reset point, not cumulative since IPL. Column availability varies by TR
level — verify with `describe QSYS2.SYSTEM_STATUS` before trusting
fields beyond `CPU_UTILIZATION`, `MAIN_STORAGE_SIZE`, `SYSTEM_ASP_USED`.

Record these metrics for severity assessment in Step 4.
~~~

This is a **mechanical transformation** YAML → Markdown prose preserving:
- Description (→ skill prose)
- SQL statement (→ fenced code block)
- Parameters (→ template placeholders or explicit notes)
- Gotchas encoded in tool descriptions (→ callouts)

For v1.1, this is a **manual copy-paste exercise** for 13 tools — ~1-2 hours. Not worth automating. If we scale to 177 tools in v1.2+, build `scripts/tools_to_skills.py` then.

### 4.4 Skill output file structure

```
.agents/skills/health-check-sql/
├── SKILL.md                     # 200-400 lines — procedure with inline SQL
└── references/
    ├── severity-thresholds.md   # ~100 lines — CPU/ASP/memory cutoffs (copy from existing health-check)
    ├── sql-gotchas.md           # ~80 lines  — TR-level differences, RESET_STATISTICS, CCSID
    └── parameter-patterns.md    # ~60 lines  — joblog_info, system_value_lookup templates
```

Main SKILL.md stays under the 500-line ceiling in the Agent Skills spec. References pull the heavy content.

---

## 5. CLI Auth Architecture

### 5.1 Constraint recap (`.planning/PROJECT.md:97`)

> *CLI-based agents use CLI's native auth, not ConnectionsService. Avoids building a second credential pipeline. Single-system CLI config (`~/.ibmi/config.yaml`, `DB2i_*` env vars) is sufficient for experimentation and single-user deployments. Multi-user per-request auth stays MCP-only.*

Verified the user has `~/.ibmi/config.yaml` on the host:

```yaml
default: dev
systems:
  dev:
    host: common1.iinthecloud.com
    port: 8076
    user: ashedivy
    password: ashedivy12345678     # plaintext — stays out of the repo
    ...
  oss:
    host: OSSBUILD.rzkh.de
    ...
```

The `ibmi` CLI binary (`/Users/adamshedivy/.nvm/versions/node/v22.15.1/bin/ibmi` — from `@ibm/ibmi-mcp-server` npm package) reads this config. The existing `agents/tools/ibmi_cli.py:67-98` invokes `ibmi sql ...` via `subprocess.run`, which picks up the config transparently on the host.

### 5.2 Config source-of-truth: external, NEVER checked in

**Verdict: `~/.ibmi/config.yaml` stays on the host. Never committed. Never generated inside the container.**

Reasoning:
- **Plaintext secrets** — user/password are literal. Checking this in leaks credentials.
- **Per-developer systems** — each developer targets different IBM i systems. Shared file = conflicts.
- **Matches the `ibmi` CLI's own convention** — it already looks at `~/.ibmi/config.yaml`.
- **Matches `~/.ixora/user_tools` mount pattern** — `compose.yaml:103-107` already bind-mounts a user-local directory with `create_host_path: true`.

### 5.3 Docker integration: bind mount, read-only, env fallback

**Recommended `compose.yaml` addition** (under `agentos-api.volumes`):

```yaml
volumes:
  - .:/app
  - agentos-data:/data
  - type: bind
    source: ${HOME}/.ixora/user_tools
    target: /data/user_tools
    bind:
      create_host_path: true
  # NEW: mount host's ibmi CLI config read-only
  - type: bind
    source: ${HOME}/.ibmi
    target: /root/.ibmi
    read_only: true
    bind:
      create_host_path: true
```

**Why `/root/.ibmi`?** Container runs as root (no `USER` directive in `Dockerfile`; same reason `~/.ixora/user_tools` works). The `ibmi` CLI resolves `~` to `$HOME` = `/root`.

**Fallback via env vars (headless / CI / Railway):**

```yaml
# compose.yaml (fallback block)
environment:
  IBMI_HOST: ${DB2i_HOST:-}
  IBMI_USER: ${DB2i_USER:-}
  IBMI_PASS: ${DB2i_PASS:-}
  IBMI_PORT: ${DB2_PORT:-8076}
  IBMI_SYSTEM: ${IBMI_SYSTEM:-dev}
```

**Precedence (documented in new `docs/cli-agents.md`):**

1. Explicit `--system <name>` flag on the CLI call
2. `IBMI_SYSTEM` env var (selects entry from mounted `~/.ibmi/config.yaml`)
3. `default:` field in mounted config
4. `IBMI_HOST` / `IBMI_USER` / `IBMI_PASS` env vars (legacy fallback)

**CONFIDENCE: MEDIUM.** Need to verify the `ibmi` CLI actually honors env-var fallback the way described. The `DB2i_*` vars are already used by the MCP server for connection-string interpolation in `tools/*.yaml`, not necessarily by the `ibmi` CLI at command invocation. **Build step A1 must verify empirically:**

```bash
# inside the container
docker exec agentos-api bash -c \
  "ibmi sql 'SELECT 1 AS X FROM SYSIBM.SYSDUMMY1' --format json"
```

— once with mounted config, once without, once with env-only. Read errors and success paths. Update docs accordingly.

### 5.4 Multi-system naming

Existing `agents/config.py:54-66` defines `system_agent_id()` and `system_agent_name()` which tag agents with `SYSTEM_ID` / `SYSTEM_NAME` when set. For v1.1:

| Scenario | Agent ID |
|----------|----------|
| Single-system, no SYSTEM_ID | `ibmi-system-health-cli` |
| Multi-system, SYSTEM_ID=dev | `ibmi-system-health-cli--dev` |
| Multi-system, SYSTEM_ID=oss | `ibmi-system-health-cli--oss` |

Reuse `system_agent_id(AGENT_ID)` as the MCP variant does — no new multi-system machinery.

The existing `agents/tools/ibmi_cli.py:69-70` has a TODO for the `--system` flag:

```python
cmd = [IBMI_CLI, *args, "--format", "json"]
# TODO: add --system flag for multi-system support (SYSTEM_ID from config)
```

**v1.1 action:** Resolve this TODO. Add `--system ${IBMI_SYSTEM}` when env var is set. Document the resolution order.

### 5.5 Documentation for new developers

Write `docs/cli-agents.md` (new) covering:

1. **Installing the `ibmi` CLI** — `npm install -g @ibm/ibmi-mcp-server` (or whatever the package ships as binary today).
2. **Creating `~/.ibmi/config.yaml`** — example with `default:` + one `systems:` entry.
3. **Running the harness** — `IBMI_SYSTEM=dev uv run python -m scripts.harness.compare --question "..." --variants mcp,cli`.
4. **Multi-system experimentation** — how to switch `dev` ↔ `oss`.
5. **Troubleshooting** — "command not found", "authentication failure", "read-only violation" — exit codes documented at `agents/tools/ibmi_cli.py:22-35`.

---

## 6. Build Order / Integration Points

### 6.1 Dependency graph

```
                      [A1] CLI config wiring
                              │
              ┌───────────────┴───────────────┐
              │                               │
     [A2] IBMiShell expansion        [A3] --system flag resolved
     (+ run_cl, run_pase,                   (ibmi_cli.py:70 TODO)
      discover_services, etc.)
              │
              └───────────────┬───────────────┐
                              │               │
                     [B1] Tool audit     [B2] Experimental
                     classification          module scaffold
                              │               │
                     [B3] Skill authoring     │
                     (health-check-sql +      │
                      references)             │
                              │               │
                              └───────┬───────┘
                                      │
                             [C1] System Health CLI agent
                             (agents/experimental/system_health_cli.py)
                                      │
                             [C2] Registry gate
                             (IXORA_ENABLE_EXPERIMENTAL)
                                      │
                             [C3] Harness script
                             (scripts/harness/compare.py)
                                      │
                             [D1] First experiment runs
                                      │
                             [D2] Findings log
                             (.planning/experiments/findings.md)
```

### 6.2 Build order (with rationale)

**Phase A — Foundation (must exist before any agent work)**

| Step | File(s) | Why First |
|------|---------|-----------|
| A1 | `compose.yaml` (bind mount), `docs/cli-agents.md`, verify `ibmi sql` works in container | Without this, CLI tool calls fail. MEDIUM confidence it "just works" — **must verify**. |
| A2 | `agents/tools/ibmi_cli.py` — add `run_cl`, `run_pase`, `discover_services`, `list_tools` (7 → ~12 tools) | Cannot author skills that reference primitives that don't exist. |
| A3 | `agents/tools/ibmi_cli.py:70` — resolve the `--system` TODO | Blocks multi-system experimentation; low cost; bundle with A2. |

**Phase B — Content authoring (can parallelize with C once A is done)**

| Step | File(s) | Why This Order |
|------|---------|----------------|
| B1 | `.planning/audit/system-health-tools.md` — classification table (~100 lines) | Explicit audit output; rationale captured in a file, not commit messages. |
| B2 | `agents/experimental/__init__.py`, `agents/experimental/system_health_cli.py` (stub) | Target for skills to reference. Can be a stub that returns "hello" before real wiring. |
| B3 | `.agents/skills/health-check-sql/SKILL.md` + `references/*.md` | Procedural knowledge the new agent will load. Must exist before meaningful health checks. |

**Phase C — Agent wiring**

| Step | File(s) | Why This Order |
|------|---------|----------------|
| C1 | `agents/experimental/system_health_cli.py` (fully wired — imports `IBMiCLITools`, loads `health-check-sql`, reuses same instruction blocks as v1.0 agent) | Needs B3 skills + A2 primitives. Uses same `_AGENT_DEFAULTS`, `build_instructions`, `Namespace.HEALTH`. |
| C2 | `app/registry.py` — add `IXORA_ENABLE_EXPERIMENTAL` gate | Registers the agent for `cli.py` and harness. Trivial change. |
| C3 | `scripts/harness/compare.py` + `runner.py` + `store.py` | Both agents registered; harness can now measure them. |

**Phase D — Experimentation (the actual milestone goal)**

| Step | File(s) | Why Last |
|------|---------|----------|
| D1 | Run harness on representative questions (morning check, specific job CPU, memory pressure) | Only useful once A-C are in place. This IS the deliverable. |
| D2 | `.planning/experiments/findings.md` | Lightweight log; one entry per comparison; explicit wins/losses/gotchas. Drives v1.2. |

### 6.3 Critical path + parallelization

- **Critical path:** A1 → A2 → B3 → C1 → C3 → D1
- **Parallelizable:**
  - B1 (audit) can run alongside A2 (shell expansion)
  - B2 (scaffold) can run alongside A1/A2
  - B3 (skill authoring) starts as soon as B1 identifies SQL patterns
- **Checkpoints:**
  - **After A1:** `docker exec agentos-api ibmi schemas` returns JSON, not an auth error. If fails, **stop and diagnose before proceeding**.
  - **After B3:** Read SKILL.md end-to-end as the model. Does each step state (1) what SQL to run, (2) what columns to read, (3) what threshold triggers what severity?
  - **After C2:** `docker compose restart agentos-api && docker compose logs agentos-api | grep system-health-cli` shows both agents loaded.
  - **After D1:** Did side-by-side reveal anything actionable? If yes, log it. If no, tune the question set.

### 6.4 Integration points (files modified vs. created)

**New files:**

```
agents/experimental/__init__.py
agents/experimental/system_health_cli.py
agents/instructions/ibmi-system-health-cli.md          # mission file (30-60 lines)
.agents/skills/health-check-sql/SKILL.md
.agents/skills/health-check-sql/references/severity-thresholds.md
.agents/skills/health-check-sql/references/sql-gotchas.md
.agents/skills/health-check-sql/references/parameter-patterns.md
scripts/harness/__init__.py
scripts/harness/compare.py
scripts/harness/runner.py
scripts/harness/trace.py
scripts/harness/diff.py
scripts/harness/store.py
.planning/audit/system-health-tools.md
.planning/experiments/findings.md
docs/cli-agents.md
```

**Modified files:**

| File | Change | Why |
|------|--------|-----|
| `compose.yaml` | Add `~/.ibmi` bind mount, `IXORA_ENABLE_EXPERIMENTAL=true`, `IBMI_SYSTEM` env passthrough | Wires CLI config into container |
| `app/registry.py` | Add `IXORA_ENABLE_EXPERIMENTAL` gate (mirror `IXORA_ENABLE_BUILDER`) | Registers the new agent |
| `agents/tools/ibmi_cli.py` | Add `run_cl`, `run_pase`, `discover_services`, `list_tools`; resolve `--system` TODO | IBMiShell expansion 7 → ~12 |
| `agents/config.py` | Add `IBMI_SYSTEM` parsing, `IBMI_CLI_CONFIG_PATH` override | Surfaces CLI config to Python |
| `cli.py` | Add `system-health-cli` to `AGENTS` dict | `uv run python cli.py --agent system-health-cli` works |
| `docs/docker-guide.md` | Document the new bind mount and env vars | Onboarding |

**Unchanged (explicitly out of scope for v1.1):**

- `agents/system_health.py` (the MCP variant) — untouched
- `agents/utils/toolsets.py`, `agents/utils/lazy_mcp.py` — no MCP retirement
- `tools/*.yaml`, `parse_mcp_tools.py`, `tools/toolsets.json` — no pipeline cleanup
- `teams/ibmi_team.py` — team routing unchanged
- `carbon-ui/` — UI unaffected; experimental agent accessible via script/CLI only

### 6.5 Data flow — MCP vs. CLI variant

**Existing MCP-based flow** (System Health v1.0):

```
User question
   │
   ▼
ibmi-system-health agent
   │  skills: health-check   (tool-name dispatch table)
   │
   ├─► MCPTools("performance", "daily_health") → HTTP → ibmi-mcp-server (:3010)
   │                                                              │
   │                                                              ▼
   │                                                       IBM i (per-request auth when enabled)
   │
   └─► Exa MCPTools → Exa API (web search)
```

**New CLI-based flow** (System Health v1.1 experimental):

```
User question
   │
   ▼
ibmi-system-health-cli agent
   │  skills: health-check-sql   (SQL patterns, not tool names)
   │  system prompt shows ~12 IBMiShell primitives, not 13 MCP tools
   │
   ├─► IBMiCLITools (subprocess.run inside agentos-api container)
   │       └─► ibmi sql "..." --format json
   │             └─► reads /root/.ibmi/config.yaml  (bind-mounted from host ~/.ibmi)
   │                   └─► TCP → IBM i   (single-system auth baked into CLI config)
   │
   └─► Exa MCPTools → Exa API (unchanged — both variants use web search)
```

**Key differences:**

| Aspect | MCP variant | CLI variant |
|--------|-------------|-------------|
| Tool transport | HTTP to ibmi-mcp-server | subprocess → native binary |
| Auth | Per-request (when `MCP_AUTH_MODE=ibmi`) or shared creds | Single-system via `~/.ibmi/config.yaml` |
| Tools in system prompt | 13 curated + 3 CORE_SQL + Exa ≈ 16+ | ~12 IBMiShell + Exa ≈ 13 |
| Tool-description token cost | ~5-8k | ~2-3k (primitives are simple) |
| Skill content style | Tool-name dispatch table | SQL pattern + interpretation |
| Progressive discovery | None (all tools preloaded) | Via `discover_services` + `describe` |
| Multi-user | Yes (ConnectionsService + MCP) | No (stays single-system) |
| Dev deployment | Unchanged (MCP server required) | Requires `~/.ibmi` bind mount |

---

## 7. Anti-Patterns

### 7.1 Creating a parallel codebase fork

**What people do:** Copy `agents/`, `app/registry.py`, `compose.yaml` into `agents-cli/`, `app/registry_cli.py`, `compose.cli.yaml`.
**Why wrong:** Two divergent codebases. Shared blocks (GUARDRAILS, FORMATTING) drift. Every bugfix applied twice. Makes "coexistence" into "parallel universes."
**Do instead:** One codebase, one registry, gated with a feature flag. The CLI variant is one more agent module.

### 7.2 Writing the CLI variant as a deep_copy of the MCP variant

**What people do:** `system_health_cli_agent = system_health_agent.deep_copy(update={"tools": [IBMiCLITools()]})`.
**Why wrong:** `deep_copy` is for team members (cheap derivation with model swap). Swapping tool infrastructure via `update` abuses the mechanism — the two agents should express two *architectures*, not one variant of the other. And `deep_copy` shares instruction strings by reference, so they can't diverge.
**Do instead:** Fresh `Agent(...)` instance in a new module. Import the same shared blocks, reference different skills, use different tools.

### 7.3 Retiring MCP tools or skills "while you're in there"

**What people do:** "Since I'm building the CLI variant, I'll delete the MCP toolset defs for System Health since we won't need them."
**Why wrong:** Violates the explicit boundary ("Explicitly deferred to v1.2+: `filtered_mcp_tools.py` retirement, `toolsets.json` cleanup, migrating remaining agents"). Couples experiment outcome to a demolition — if the CLI pattern underperforms, you've demolished the fallback.
**Do instead:** Zero deletions in v1.1. Every file either gets added or remains unchanged.

### 7.4 Encoding tool knowledge in the agent's instructions

**What people do:** Add a block like "Use `run_sql` for simple selects, `describe` before every query" to the agent mission file.
**Why wrong:** Pollutes instructions with tool documentation — violates the rule from `docs/AGENT_DESIGN.md:125-133`. The point of the three-layer architecture is instructions = identity, tool descriptions = tool docs, skills = procedures. Mixing them is the exact failure mode issue #87 is trying to fix.
**Do instead:** Mission is 30-60 lines (WHO/WHAT). Tool docstrings are self-sufficient. The skill says WHEN to use which primitive.

### 7.5 Building the harness inside AgentOS

**What people do:** Add a FastAPI endpoint `POST /experiments/compare` with validation, auth, streaming, and persistence.
**Why wrong:** Iteration speed is priority 1. Every harness change means a container restart. The API surface is premature until we know what questions the harness needs to answer.
**Do instead:** Pure Python script under `scripts/harness/`. Invoke via `uv run python -m scripts.harness.compare`. Artifacts go to `.planning/experiments/`. Promote to API/UI only after the pattern stabilizes.

### 7.6 Comparing before the CLI agent is stable

**What people do:** Run the harness 50 times on day 1 to catch every regression, before skills are even authored.
**Why wrong:** Noise >> signal. Early runs measure a half-built state, not architecture merits.
**Do instead:** Follow A → B → C → D order. Smoke-test the agent manually on 2-3 questions before the first harness run. Experiment #1 starts when the agent feels stable enough to measure.

---

## 8. Integration Points Summary

### 8.1 External services

| Service | Integration pattern | Notes |
|---------|---------------------|-------|
| `ibmi-mcp-server` (:3010) | HTTP via `MCPTools` — **unchanged** | MCP variant continues using this. CLI variant bypasses entirely. |
| IBM i system (:8076) | Direct TCP from `ibmi` CLI (container-mounted binary) | New path: subprocess → CLI → IBM i. No MCP intermediary. |
| `ibmi` CLI binary | `subprocess.run([IBMI_CLI, ...])` via `IBMiCLITools._run_cli` | Already exists. Needs expansion + `--system` flag. |
| Exa search API | `MCPTools(url=EXA_MCP_URL)` — unchanged | Both variants use this. |
| PostgreSQL (:5432) | `PostgresDb` via db_url — unchanged | Both variants share the session store. |

### 8.2 Internal boundaries

| Boundary | Communication | Notes |
|----------|---------------|-------|
| `agents/experimental/system_health_cli.py` ↔ `agents/tools/ibmi_cli.py` | Direct import (`IBMiCLITools()`) | Same module; no injection layer |
| `agents/experimental/system_health_cli.py` ↔ `.agents/skills/health-check-sql/` | `LocalSkills(str(SKILLS_DIR / "health-check-sql"))` | Path-based; zero Agno changes |
| `agents/experimental/system_health_cli.py` ↔ `learnings/` | `get_agent_learning(Namespace.HEALTH)` — **same namespace as MCP variant** | **Open question (LOW confidence):** sharing the namespace means cross-pollination; may want a `Namespace.HEALTH_CLI` if contamination is measured. |
| `scripts/harness/compare.py` ↔ agent modules | Direct import (reuses `cli.py:load_agent` pattern) | No API call; runs in same venv |
| `scripts/harness/compare.py` ↔ `.planning/experiments/` | Writes JSON + markdown artifacts | Gitignored until findings worth committing |

---

## 9. Confidence Assessment per Area

| Area | Confidence | Notes |
|------|------------|-------|
| **Dual-agent registry pattern** | HIGH | Verified by reading `app/registry.py` AST extractor + existing `IXORA_ENABLE_BUILDER` gate. Exact same pattern, extended one step. |
| **Agno `Skills` + `LocalSkills` hot-swap** | MEDIUM–HIGH | Read the source. Loaders work, frontmatter parser matches the open spec, `reload()` exists. Hot-reload-without-restart is **LOW** confidence until tested (may need agent rebind). |
| **`deep_copy` is wrong for A/B** | HIGH | Read `agent/_utils.py:deep_copy_field`. MCP tools shared by reference (`_utils.py:168-193`). Design intent is per-request derivation, not architecture variants. |
| **CLI config bind mount works** | MEDIUM | Pattern proven (`~/.ixora/user_tools` does this today). The CLI binary honoring `/root/.ibmi/config.yaml` under Docker + env-var fallback needs empirical verification in build step A1. |
| **Tool → skill extraction is mechanical** | HIGH | Read 2 of the 13 YAML tool files end-to-end. SQL + description is all that survives. |
| **Harness as a script (not endpoint)** | HIGH | Priority 1 is iteration speed. Every alternative adds restart/deploy cost. |
| **Skill splits (shared refs, split SKILL.md)** | MEDIUM | Pattern is clear; exact split line is a v1.1 content-authoring decision, not a research finding. Revisit during B3. |
| **Multi-system naming via existing helpers** | HIGH | `system_agent_id()` / `system_agent_name()` already handle this. |
| **Team routing unchanged** | HIGH | Team has a hardcoded dependency list — not including the experimental agent is the same as not wiring it in. |
| **Learning namespace shared between variants** | LOW–MEDIUM | Proposed both variants share `Namespace.HEALTH`. Unvalidated. Flagged as open question. |

---

## 10. Sources

### Ixora codebase (primary)
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/.planning/PROJECT.md` — milestone goals, decisions, constraints
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/app/registry.py` — registry machinery, AST-based AGENT_ID extraction, feature flag pattern
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/app/deployment.py` — YAML config loading, dependency resolution
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/app/factory.py` — `create_agent_os` entry point
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/app/_patch_agno_deep_copy.py` — `deep_copy` patch rationale
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/agents/system_health.py` — canonical MCP-based agent pattern
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/agents/agent_builder.py` — existing CLI-based agent (IBMiCLITools reference)
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/agents/tools/ibmi_cli.py` — IBMiCLITools source (7 tools today)
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/agents/tools/builder.py` — AgentBuilderTools (registration pattern reference)
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/agents/utils/toolsets.py` — `mcp_tools()`, `collect_tools()`, MCP auth routing
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/agents/utils/common.py` — shared instruction blocks, `build_instructions()`
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/agents/config.py` — env parsing, `SKILLS_DIR`, `IBMI_CLI`, multi-system helpers
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/agents/text2sql.py` — second reference for skills + MCP SQL tools
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/cli.py` — REPL pattern, `load_agent`, `MCP_URL` localhost override
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/compose.yaml` — bind mount patterns, `IXORA_ENABLE_BUILDER` precedent
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/docs/AGENT_DESIGN.md` — canonical three-layer spec (v1.0)
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/docs/agents.md` — agent inventory, team composition
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/docs/agent-builder.md` — existing local-only CLI agent docs
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/.agents/skills/health-check/SKILL.md` — existing skill format (tool-name dispatch)
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/.agents/skills/schema-exploration/SKILL.md` — multi-reference skill pattern
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/tools/performance.yaml` — System Health tool source material (11 tools)
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/tools/daily-health.yaml` — System Health tool source material (2 tools)
- `/Users/adamshedivy/.ibmi/config.yaml` — host CLI config (verified: `dev` single-system, `oss` secondary)
- `/tmp/issue-87.txt` — driving issue, skills + tools + harness composition model

### Agno framework (source code read)
- `.venv/lib/python3.13/site-packages/agno/skills/skill.py` — `Skill` dataclass shape
- `.venv/lib/python3.13/site-packages/agno/skills/loaders/local.py` — `LocalSkills`, frontmatter parser, references discovery
- `.venv/lib/python3.13/site-packages/agno/skills/agent_skills.py` — `Skills` class, `reload()`, progressive disclosure prompt builder
- `.venv/lib/python3.13/site-packages/agno/agent/agent.py` — `Agent` class, `skills` field, `deep_copy` method signature
- `.venv/lib/python3.13/site-packages/agno/agent/_utils.py` — `deep_copy` and `deep_copy_field` implementation (MCP tools shared by reference)

### External
- [Agent Skills Specification (agentskills.io)](https://agentskills.io/specification) — authoritative SKILL.md format, frontmatter fields, progressive disclosure stages — HIGH confidence
- [Agno Framework documentation](https://docs.agno.com) — HIGH confidence on APIs directly verified in site-packages; website itself had 404s on some paths
- [Agno GitHub repository](https://github.com/agno-agi/agno) — source for everything confirmed via site-packages
- [Seeing Like an Agent — Anthropic](https://www.anthropic.com/engineering/seeing-like-an-agent) — driving philosophy for issue #87
- [Demystifying evals for AI agents — Anthropic](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents) — harness concept, transcript/trace semantics
- [Evaluate Coding Agents — Promptfoo](https://www.promptfoo.dev/docs/guides/evaluate-coding-agents/) — trajectory-based assertions, tool-call verification (reference for v1.2+)
- [EleutherAI lm-evaluation-harness](https://github.com/EleutherAI/lm-evaluation-harness) — "harness = same benchmark on different configurations" framing
- [The SKILL.md Pattern — Bibek Poudel, Feb 2026](https://bibek-poudel.medium.com/the-skill-md-pattern-how-to-write-ai-agent-skills-that-actually-work-72a3169dd7ee) — progressive disclosure token savings (~84-91% reduction quoted)
- [Agent Harness Engineering Guide — QubitTool, 2026](https://qubittool.com/blog/agent-harness-evaluation-guide) — "the harness is the product," Manus rebuild framing
- [A/B Testing AI Agents — RelevanceAI](https://relevanceai.com/agent-templates-tasks/a-b-testing-ai-agents) — context on A/B patterns in agent deployment
- [AgentA/B — arXiv:2504.09723](https://arxiv.org/html/2504.09723v1) — research on scalable agent A/B testing
- [Agent Skills SDK — Microsoft](https://techcommunity.microsoft.com/blog/azuredevcommunityblog/giving-your-ai-agents-reliable-skills-with-the-agent-skills-sdk/4497074) — reference for portable skill packages

---

## Appendix A — Concrete SKILL.md Example

For the benefit of the roadmap consumer, here's what `.agents/skills/health-check-sql/SKILL.md` looks like in practice:

~~~markdown
---
name: health-check-sql
description: >
  System health assessment via SQL patterns against QSYS2 services.
  Load when the user asks about system health, CPU usage, memory pressure,
  "how is the system doing?", or wants a morning health check.
---

# Health Check Procedure (SQL-native)

Systematic IBM i health assessment using direct SQL against QSYS2 services.
Produces a severity-rated summary across CPU, memory, storage, and workload.

## Before You Start

ALWAYS inspect the schema before running any query below. Column availability
varies by TR level.

    describe QSYS2.SYSTEM_STATUS
    describe QSYS2.ACTIVE_JOB_INFO

Trust the describe output, not this skill's SQL samples. See
references/sql-gotchas.md for known TR-level differences.

## Step 1 — Overall picture

Get the system-wide snapshot first. Always the starting point.

```sql
SELECT * FROM TABLE(QSYS2.SYSTEM_STATUS(
    RESET_STATISTICS => 'YES',
    DETAILED_INFO    => 'ALL'
))
```

Record:
- `CPU_UTILIZATION` (0-100)
- `MAIN_STORAGE_SIZE` (KB)
- `SYSTEM_ASP_USED` (%)
- `TOTAL_JOBS_IN_SYSTEM`, `ACTIVE_JOBS_IN_SYSTEM`

See references/severity-thresholds.md for Normal/Warning/Critical cutoffs.

## Step 2 — Memory pools (if warranted)

Call this if Step 1 showed high storage, or the user asked about memory:

```sql
SELECT POOL_NAME, CURRENT_SIZE, DEFINED_SIZE,
       MAXIMUM_ACTIVE_THREADS, CURRENT_THREADS, RESERVED_SIZE
FROM TABLE(QSYS2.MEMORY_POOL(RESET_STATISTICS => 'YES'))
```

...(continues: Steps 3-5 with active_job_info, temp storage, joblog if needed)...

## References
- `references/severity-thresholds.md` — CPU/ASP/memory cutoffs
- `references/sql-gotchas.md` — TR-level differences, CCSID issues
- `references/parameter-patterns.md` — parameterized SQL templates
~~~

**Target length: ~200-300 lines.** Under the 500-line ceiling from the Agent Skills spec. References carry the heavy content.

---

*Architecture research for: dual-architecture (MCP + CLI) agent coexistence in Ixora*
*Researched: 2026-04-13*
*Downstream consumer: v1.1 roadmap / phase planning*
