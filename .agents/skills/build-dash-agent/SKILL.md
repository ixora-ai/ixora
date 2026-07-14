---
name: build-dash-agent
description: Build a domain-scoped data team (Leader + Analyst + Engineer) for an IBM i library in the Ixora project using the agents/dash template. Use when the user asks to create a dash agent / dash team / dash domain for an IBM i library or schema, scaffold a new dash example like the toystore or employees ones, add an Analyst+Engineer pair that queries a specific library, or register a DashDomainConfig-based team. Handles schema exploration with the ibmi CLI, knowledge file layout (tables/queries/business), ibmi-vs-postgres storage_backend selection, correct TEAMS registration in app/registry.py, and the knowledge autoseed wiring.
---

# Build a Dash Agent

Produce a new `agents/dash/examples/<domain>/` that, once registered, spins up a three-role data team on AgentOS:

- **Leader** — `TeamMode.coordinate`, routes questions
- **Analyst** — read-only SQL + knowledge search
- **Engineer** — creates derived views/tables in a dedicated write target

## Mental model

Each domain is declared by one `DashDomainConfig` that the factory (`make_dash_team`) expands into the three roles plus a per-domain PgVector `Knowledge` instance. The knowledge directory has three subdirectories that the factory reads at build time and autoseeds into PgVector on startup:

- `tables/*.json` — table metadata, rendered into the Analyst and Engineer instructions as a semantic model (no knowledge search needed for "which tables exist").
- `queries/*.sql` — validated reusable queries with header tags (parsed by the knowledge index).
- `business/*.md` — free-form conventions, metric definitions, gotchas.

## When NOT to use this skill

- Modifying an existing non-dash agent (system_health, text2sql, etc.) — those are single-agent modules, different pattern.
- Adding a tool to the dash template — that's a template change, not a new domain.
- The user wants a pure single-agent instead of a team — use `agents/base.py` conventions directly.

## Prerequisites

- Working directory is the **Ixora repo** (contains `agents/dash/`).
- The `ibmi` CLI is authenticated (`ibmi schemas` returns libraries) for schema exploration.
- Docker stack is either up or will be brought up afterwards.

## Workflow

### 1. Explore the source library

Use the `ibmi` CLI — not the MCP server — to build a concrete picture of what's there before writing knowledge files.

```bash
ibmi tables <LIBRARY> --format markdown             # objects + row counts
ibmi columns <LIBRARY> <TABLE> --format markdown    # per-column types + headings
ibmi sql "SELECT * FROM <LIB>.<TBL> FETCH FIRST 3 ROWS ONLY" --format markdown
ibmi sql "SELECT DISTINCT <col> FROM <LIB>.<TBL>"   # cardinality checks
```

Record for each candidate table: row count, primary key / join keys, any pre-extracted helper columns, CHAR fixed-width columns (trimming gotchas), date ranges, distinct-value sets for enum-ish columns, known variant tables.

### 2. Choose the storage backend

See [references/storage-backends.md](references/storage-backends.md) for the full decision. Two options:

- **`storage_backend="ibmi"`** (default) — Engineer writes views/tables back to an IBM i library via MCP `execute_sql`. Pick this when derived assets must live on the IBM i.
- **`storage_backend="postgres"`** — Engineer writes to a Postgres schema on the Ixora `agentos-db` via `SQLTools`. Pick this when you want analytics outputs isolated from production IBM i (mirrors the official Agno dash pattern). Engineer still *reads* IBM i via MCP for source data (ETL).

For postgres, the `write_library` **must** match `[a-z_][a-z0-9_]*` (validated in `__post_init__`).

### 3. Scaffold the directory

Run the scaffold script to create the example with templates pre-filled, or copy from `assets/templates/` manually.

```bash
.claude/skills/build-dash-agent/scripts/scaffold_domain.py \
    --domain-id toystore \
    --domain-name "Toystore Analytics" \
    --read-libs TOYSTORE3 \
    --write-library dash_toystore \
    --storage postgres \
    --repo .
```

This creates:

```
agents/dash/examples/<domain_id>/
├── __init__.py
├── domain.py                       # DashDomainConfig + bundle
└── knowledge/
    ├── tables/_example.json        # <replace/extend from Step 4>
    ├── queries/_example.sql        # <replace/extend from Step 4>
    └── business/conventions.md     # <fill in from Step 4>
```

Claude — after the skeleton exists, tune `domain.py` so the `description` field accurately summarizes the domain (the Leader uses it). Example lives in the template.

### 4. Populate knowledge files

See [references/knowledge-format.md](references/knowledge-format.md) for the exact schemas. Quick shape:

- **One `tables/<snake_name>.json` per table you want the Analyst to know by name.** The Engineer also sees these — include data-quality notes (fixed-width CHAR gotchas, variant tables, "use this column not that one" rules). Delete the `_example.json` placeholder.
- **A few `queries/<label>.sql` files** wrapped in `<query>...</query>` header tags — small, correct, parameterized examples of the canonical patterns for this domain (monthly revenue, top-N by metric, etc.). Delete the `_example.sql` placeholder.
- **`business/conventions.md`** with canonical metric definitions, time-filtering rules, string-column gotchas, lab/schema naming, and "things not to do." This is read verbatim by the Analyst at search time — write it like a PR review comment, not a tutorial.

Write knowledge from the evidence gathered in Step 1 — never fabricate columns or ranges. If uncertain, sample again with `ibmi sql`.

### 5. Register in `app/registry.py` TEAMS

**Critical correction:** the dash README and example docstrings say to register in `_STANDALONE_AGENT_MODULES`. That is wrong. AgentOS strictly separates `agents: List[Agent]` from `teams: List[Team]` — a dash bundle's `bundle.team` is a `Team`, not an `Agent`. Register in `TEAMS` instead.

See [references/registration.md](references/registration.md) for the full snippet. Shape:

```python
TEAMS: dict[str, ComponentSpec] = {
    # ...existing entries...
    "ibmi-dash-<domain_id>": ComponentSpec(
        "ibmi-dash-<domain_id>",
        "agents.dash.examples.<domain_id>.domain",
        "<domain_id>_team",
    ),
}
```

Also add the team key to `LEGACY_DEFAULT_SELECTION["teams"]` for predictable ordering under `teams: all`.

### 6. Validate and restart

Mandatory per `CLAUDE.md`:

```bash
uv run ruff check .
uv run mypy . --config-file pyproject.toml
```

Then bring the stack up. **For source-code-only changes**, a restart is enough:

```bash
docker compose restart agentos-api
```

If the change also touches `pyproject.toml` / `requirements.txt`, do `docker compose up -d --build agentos-api`.

### 7. Verify

```bash
# Team shows up in the AgentOS API
curl -s http://localhost:8000/teams | python -c \
    "import sys,json; [print(f'- {t[\"id\"]}') for t in json.load(sys.stdin)]"

# PgVector tables created + populated by autoseed
docker exec agentos-db psql -U ai -d ai \
    -c "SELECT COUNT(*) FROM dash_<domain_id>;"
```

If the knowledge count is zero, autoseed failed silently — check `docker logs agentos-api --tail 500 | grep -iE 'autoseed|seed.*knowledge'` for the per-domain exception.

## Common mistakes

- **Registering in `_STANDALONE_AGENT_MODULES`** — see [references/registration.md](references/registration.md).
- **Writing `TOYLAB` for a postgres backend** — `write_library` for postgres must be lowercase snake_case (e.g., `dash_toystore`). The config validator will raise `ValueError` at import time.
- **Fabricated columns** in `tables/*.json` — always derive from `ibmi columns` output. LLM knowledge of TPC-H-ish schemas is close enough to be dangerous but not correct.
- **Forgetting the write-library check in business/conventions.md** — the Engineer's instruction-based write guard needs to match what's in conventions (drop rules, naming, forbidden schemas).
- **Not running ruff + mypy before restarting** — a broken import crashes the entire AgentOS boot, not just the new team.
- **Expecting `docker compose restart` to pick up dependency changes** — it won't. Only source changes. Requirements need a rebuild.

## References

- [references/registration.md](references/registration.md) — Exact app/registry.py change, TEAMS vs agents distinction, deployment config behavior.
- [references/knowledge-format.md](references/knowledge-format.md) — JSON schema for tables, `<query>` header tags for SQL, business convention structure.
- [references/storage-backends.md](references/storage-backends.md) — ibmi vs postgres trade-offs, ETL pattern, what each role can touch.

## Templates

`assets/templates/` contains ready-to-copy skeletons. The scaffold script uses them; read them directly if you need to hand-tune before scripting:

- `assets/templates/domain.py.template` — DashDomainConfig + bundle + entry points (`.template` suffix so IDE type-checkers skip the placeholder syntax)
- `assets/templates/knowledge/tables/_example.json` — table metadata shape
- `assets/templates/knowledge/queries/_example.sql` — validated query shape with header tags
- `assets/templates/knowledge/business/conventions.md` — business conventions shape
