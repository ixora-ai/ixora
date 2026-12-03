---
name: build-dash-agent
description: Scaffold a dash domain, a Leader, Analyst, and Engineer data team over one IBM i library, on the Ixora repo's `agents/dash` template (`DashDomainConfig`, `make_dash_team`). The template exists only on the unmerged `feat/dash-agent-template` branch, not on main. Use when the user asks for a dash agent, dash team, or dash domain for an IBM i library or schema, a new dash example like toystore or employees, or to register a DashDomainConfig team. Covers exploring the library with the `ibmi` CLI, the knowledge files (tables, queries, business), choosing the ibmi or postgres storage backend, and registering the team in `TEAMS` in `app/registry.py`.
metadata:
  internal: true
---

# Build a dash domain

A dash domain is one `DashDomainConfig` in `agents/dash/examples/<domain_id>/domain.py`. `make_dash_team` expands it into a coordinate-mode Leader, a read-only Analyst, and an Engineer that builds derived views and tables in one write target, plus a PgVector knowledge base for the domain. The domain's `knowledge/` folder feeds both:

- `tables/*.json` are rendered into the Analyst and Engineer instructions as a semantic model.
- `queries/*.sql` are validated example queries with a fixed comment header.
- `business/*.md` holds metric definitions, conventions, and gotchas.

At startup the knowledge autoseed loads all three into PgVector.

## Check the branch first

`agents/dash/`, `app/registry.py`, and its `TEAMS` dict exist only on `feat/dash-agent-template`. Main and later branches register components under `app/packs/` and have no dash template. If `agents/dash/__init__.py` is missing, tell the user and stop: this skill cannot build on that tree, and the scaffold script refuses to run there. Do not recreate the template from this skill.

## Workflow

The order matters: the knowledge files come from what exploration finds, and registration needs the module to exist.

1. **Explore the library.** Use the `ibmi` CLI to learn the tables before writing knowledge:

   ```bash
   ibmi tables <LIBRARY> --format markdown
   ibmi columns <LIBRARY> <TABLE> --format markdown
   ibmi sql 'SELECT * FROM <LIBRARY>.<TABLE> FETCH FIRST 3 ROWS ONLY' --format markdown
   ```

   For each table worth knowing, record the row count, keys and join columns, fixed-width `CHAR` columns that need `TRIM`, date ranges, the value sets of code columns, and variant tables that look alike.

2. **Pick the storage backend.** The default is `ibmi`: the Engineer writes views and tables to an IBM i library. Choose `postgres` when derived outputs should stay off the production IBM i; the Engineer then writes to a schema in `agentos-db` and still reads the source library. Read [references/storage-backends.md](references/storage-backends.md) when the user has not decided, or when the Engineer's write path or ETL pattern matters.

3. **Scaffold the domain.**

   ```bash
   python3 <skill-dir>/scripts/scaffold_domain.py \
       --domain-id toystore --domain-name "Toystore Analytics" \
       --read-libs TOYSTORE3 --write-library dash_toystore --storage postgres \
       --repo <checkout of feat/dash-agent-template>
   ```

   `<skill-dir>` is this skill's directory. The script creates `agents/dash/examples/<domain_id>/` with `domain.py` and placeholder knowledge files. Then replace the `description` in `domain.py` with an accurate summary of the domain; the Leader routes on it.

4. **Write the knowledge files** from the evidence you gathered, and delete the `_example` placeholders. Read [references/knowledge-format.md](references/knowledge-format.md) before writing them: the factory reads specific fields from the table JSON, and the query files follow a fixed header layout.

5. **Register the team** in `TEAMS` in `app/registry.py`, and add its key to `LEGACY_DEFAULT_SELECTION["teams"]`. Read [references/registration.md](references/registration.md) for the entry.

6. **Lint, then restart.**

   ```bash
   uv run ruff check .
   uv run mypy . --config-file pyproject.toml
   docker compose restart agentos-api          # source changes
   docker compose up -d --build agentos-api    # pyproject.toml or requirements.txt changes
   ```

7. **Verify** that the team is served and its knowledge is seeded:

   ```bash
   curl -s http://localhost:8000/teams | python -c "import sys, json; [print(t['id']) for t in json.load(sys.stdin)]"
   docker compose exec agentos-db psql -U ai -d ai -c "SELECT COUNT(*) FROM dash_<domain_id>;"
   ```

   Expect `ibmi-dash-<domain_id>` in the list and a non-zero count. A zero count means autoseed failed without stopping the boot; find the domain's exception with `docker compose logs agentos-api --tail 500 | grep -iE 'autoseed|seed.*knowledge'`.

## Gotchas

- Register the team in `TEAMS`, not `_STANDALONE_AGENT_MODULES`. The template's `README.md` and the employees example's docstring say otherwise; they are wrong, because `bundle.team` is a `Team` and AgentOS takes agents and teams in separate lists.
- Use a domain id of lowercase letters and digits only (`toystore`). `DashDomainConfig` accepts hyphens and rejects underscores, but the id is also the package name and the prefix of the module's variables (`<domain_id>_team`), where a hyphen is a syntax error. The scaffold script enforces this.
- A postgres `write_library` must match `[a-z_][a-z0-9_]*` (for example `dash_toystore`). An IBM i style name such as `TOYLAB` raises `ValueError` when the module is imported.
- Derive every column in `tables/*.json` from `ibmi columns` output. Schemas that resemble TPC-H are close enough to guess and wrong in the details.
- The Engineer's write guard is instruction-based. The write target, naming, and drop rules in `business/conventions.md` must match the domain's `write_library`.
- A broken import in the new module stops the whole AgentOS boot, not just the new team, so lint before restarting.
