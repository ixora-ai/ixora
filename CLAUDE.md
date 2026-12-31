# CLAUDE.md

Ixora is an experimental open source agent runtime for IBM i, built on **Agno AgentOS**. Its agents do work on databases through SQL, IBM i among them. This repo is the runtime: the agent API, the web UI and Postgres. The `ixora` CLI (`ixora-cli` repo) is the client, and the public docs are in `mintlify-docs`.

Python 3.12+ · FastAPI/AgentOS · Next.js/Carbon UI · Postgres+pgvector · Docker Compose. **Prefix every Python command with `uv run`.** Workspace orientation and the conventions that span repos live in the workspace-root `CLAUDE.md`.

## Principles

Use these to decide a design question before you read the detailed docs.

1. **SQL is the interface to a database.** An agent reads and changes a database through SQL, and an IBM i through SQL statements and the IBM i SQL services. A tool call on an `ibmi` source runs in the API process, through `IBMiToolkit` over Mapepire. A tool call on any other source type runs in an MCP Toolbox child process that the API starts (`toolbox/`). A new IBM i capability is a SQL tool first.
2. **Agents are data.** An agent is a manifest, one Markdown file with YAML front matter (`agent.md`), that a user applies with `ixora agents apply`. The instance stores it as a versioned component. The `core` pack declares only knowledge bases. Ixora Assistant (`superagent`) is the default agent, and the four IBM i agents and `ibmi-team` are example manifests in the `ixora-ai/ibmi-examples` repository. To add or show an agent, write a manifest (see `ixora-ai/cookbook` and `ixora-ai/ibmi-examples`; `make examples` clones both into `.examples/`). Add a code-defined agent only when the task asks for a new built-in; a code-defined agent may not carry `IBMiToolkit`: the run guard refuses it with 409 `agent_needs_conversion`.
3. **Ixora is a thin layer on agno.** Find the agno API that covers a need before you write code. Consult the official agno code at https://github.com/agno-agi/agno.git: read the source and its cookbook to confirm how an API behaves, instead of relying on memory. Ixora adds what IBM i needs: connections, the vault, sources, run overrides and manifests. The `agno-style` skill lists which agno idioms to use and which are too much at this scale.
4. **The CLI is the control plane.** An instance is three containers that the operator runs with compose. All state lives in the instance: users, roles, connections, model providers, agents. The CLI reaches it over HTTP. Models, provider keys and roles change without a restart. Nothing depends on os.agno.com.
5. **The database login is the authority.** For an IBM i, that is the user profile of the source's connection. Ixora does not manage database logins or user profiles and does not replace the database's security. A tool call runs under a stored connection, and that login's authority decides what the call can do.
6. **Security stays strict.** The status "experimental" does not relax the vault, sign-in, the read-only floor or the approval step for writes. A change to one of these needs the owner's decision.

## What "experimental" means for your work

- Be ambitious. Propose the better design, including a large one, and say what it costs.
- Break and delete. No compatibility shims, no deprecation periods, no dead version gates. Remove the code that a new design replaces.
- Choose the smallest design that works at this scale. Do not add abstraction or configuration for a future need.

## Layout

`carbon-ui` → `agentos-api` → IBM i (Mapepire, :8076) or another database (through an MCP Toolbox child process of the API), with `agentos-db` (Postgres+pgvector) behind the API. The source build uses ports 8000, 3000 and 5432. The release compose file uses 18000, 13000 and 15432.

| Path | Holds |
|---|---|
| `app/` | `factory.py` builds the AgentOS; `app/packs/catalog/` declares the built-in components (today only knowledge bases) |
| `agents/` | Shared agent code, the IBM i Studio agent (in no pack), and `IBMiToolkit` (`agents/tools/ibmi/`) |
| `mapepire/` | The Mapepire wire client and pools |
| `runtime/`, `connections/`, `vault/` | Which connection a tool call runs on (sources, run overrides, the run guard), and where its password comes from |
| `sources/`, `toolbox/` | An agent's sources and the checks on their documents; the MCP Toolbox child processes that run non-IBM i sources |
| `auth/` | Sign-in, principals, roles, service accounts |
| `interfaces/` | Slack bots: agno's Slack interface, one per agent or team |
| `registry/`, `skills/`, `toolkits/`, `knowledge/`, `learning/` | Stored components and what a manifest can attach |
| `db/` | The `ixora` schema and the boot migration |
| `tools/*.yaml` | The curated IBM i SQL tools |

Work from the code. Before you change a component, read an existing one and copy its shape.

## Dev loop

```bash
docker compose up -d
docker compose restart agentos-api      # after every Python edit; there is no hot reload by default
```

**Verify each change end to end, on the running stack and against a real IBM i.** Green lint and tests are not verification. Drive the instance with the `ixora` CLI (`agents run`, `traces`, `sessions`), on a stored connection to an IBM i dev system; the `use-ixora` skill owns that surface. Report what you ran and what the system returned. If you could not reach an IBM i, say so.

To wait for the API in a script, read `docker inspect --format '{{.State.Health.Status}}'`. The live test tier (`make test-live`, marker `requires_ibmi`) needs `DB2i_HOST/USER/PASS` and skips without them.

Tests, the test tiers, and the files to regenerate after an edit are in `CONTRIBUTING.md` → Tests and checks. `make lint` and `make test-*` mirror CI. CI fails when `make manifest` or `make manifest-schema` output is stale.

## Rules that are easy to break

Each rule names the doc that explains it.

- Never write a model ID from memory. Resolution order: `docs/config.md`.
- Database credentials, IBM i included, never come from the environment. A tool call runs on the stored connection of the agent's source, or on a connection a person names for one run when the manifest sets `allow_override: true`: `docs/agent-runtime/README.md`.
- Write roles only through ixora's routes and `PrincipalService`. agno's `/authz` writes are refused: `auth/README.md`.
- The API runs one uvicorn worker, because Mapepire pools live in process memory: `docs/architecture.md`.
- Schema changes run at boot from `db/migrate.py`. Additive changes apply on their own. A rename, a drop, a data move or a change to an existing column needs an explicit step. A new database or vector table must be added there: `docs/architecture.md` → Boot migration.
- A path-based knowledge insert leaves metadata NULL. Follow `knowledge/security/knowledge_base.py`.
- `config.settings` is a frozen singleton that reads the environment once at startup. Do not instantiate or change config elsewhere.
- Tests never read the repo-root `.env`. A test sets what it needs with `monkeypatch.setenv`.
- Prefer sync code. agno's auto-init usually makes async unnecessary.
- `.agents/skills/` holds skills for coding agents that work on this repo. Each one sets `metadata.internal: true`, so `npx skills` does not offer it to users. `.skills/` holds the skills shipped to the platform's own agents.
- `_archive/` is excluded from lint and coverage. `.project/` is gitignored scratch.

## Docs

| Doc | Focus |
|---|---|
| `docs/README.md` | Index of every platform doc |
| `CONTRIBUTING.md` | Local stack, sign-in, adding components, tests and checks |
| `docs/architecture.md` | Services, IBM i execution, tool pipeline, storage, boot migration |
| `docs/agent-builder.md` | Manifest agents: format, apply and diff, versions, SQL tool YAML |
| `docs/agent-runtime/` | Connections, sources, run overrides, the vault, the decision log |
| `docs/auth/` · `auth/README.md` | Sign-in, roles, service accounts, security model |
| `docs/agents.md` · `docs/teams.md` | Ixora Assistant, the IBM i example agents and team, team manifests |
| `docs/deployment.md` · `docs/registry.md` | Pack selection, the artifact index, the component registry |
| `docs/skills.md` · `docs/toolkits.md` · `docs/knowledge.md` · `docs/learning.md` | What a manifest can attach |
| `docs/interfaces.md` | Slack bots and who a Slack message runs as |
| `docs/config.md` · `docs/docker-guide.md` | Settings, Docker and Podman |
