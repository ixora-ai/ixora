# Contributing to ixora

This guide is for IBM team members and coding agents working on this repo. It covers the local stack, signing in, extending the platform, and the checks a change must pass.

## Architecture in brief

```text
carbon-ui (:3000) ──▶ agentos-api (:8000) ──Mapepire (:8076)──▶ IBM i
                          │   └── Toolbox child process ──▶ Postgres, MySQL, SQLite, …
                          ▼
                   agentos-db (:5432)
```

| Service | Port | Purpose |
|---|---|---|
| `agentos-db` | 5432 | Postgres + pgvector: sessions, memory, embeddings, principals, the vault, connections |
| `agentos-api` | 8000 | FastAPI/AgentOS backend. Runs every IBM i tool call in-process over Mapepire, and starts an MCP Toolbox child process for an agent's other sources |
| `carbon-ui` | 3000 | Next.js 16 chat UI (IBM Carbon Design System) |

- Agents are `ixora/v3` manifests that users apply with `ixora agents apply`; the instance stores each one as a versioned component. The code-defined components (in the default deployment, only the knowledge bases) are declared as packs under `app/packs/catalog/`, and `app/factory.py` loads the selected packs at startup.
- An `ibmi` source's tools run through `IBMiToolkit` (`agents/tools/ibmi/`). Its Mapepire backend (`agents/tools/ibmi/backends/mapepire.py`, wire client in `mapepire/`) opens jobs on the IBM i.
- Every other source type runs through MCP Toolbox for Databases: the API starts one Toolbox child process for the agent and stops it when it is idle (`toolbox/`).
- Each tool call runs on the stored connection of the agent's source (`runtime/`, `connections/`, `sources/`). Its secrets come from the vault (`vault/`).

Details: [docs/architecture.md](docs/architecture.md). Agent runtime model: [docs/agent-runtime/README.md](docs/agent-runtime/README.md).

## Run the local stack

Prerequisites: Docker or Podman, an Anthropic API key, a database to connect to (an IBM i running the Mapepire server, or Postgres, MySQL or SQLite), and the `ixora` CLI.

1. Create `.env`:

   ```bash
   git clone https://github.com/ixora-ai/ixora.git && cd ixora
   cp example.env .env
   ```

   Set `DB_PASS` in `.env` to a password of your choice for the stack's Postgres (compose refuses to start without one).

2. Start the stack and check it:

   ```bash
   docker compose up -d
   curl http://localhost:8000/health
   ```

3. Register the stack with the CLI: follow [Sign in to a token-mode stack](#sign-in-to-a-token-mode-stack).

4. Add a model provider (the key is sealed in the vault; add `openai` too for knowledge embeddings) and store a connection:

   ```bash
   ixora models providers add anthropic   # prompts for the key
   ixora connections add acmedev --type ibmi --host db.example.com --user DEVUSER
   ```

5. Open the web UI signed in with `ixora ui`. The UI is at <http://localhost:3000>.

After a Python edit, run `docker compose restart agentos-api`. There is no hot reload by default. The `rag` compose profile, Podman, and troubleshooting: [docs/docker-guide.md](docs/docker-guide.md).

### Connect os.agno.com

1. On [os.agno.com](https://os.agno.com), add the endpoint `http://localhost:8000`. The browser reaches the local API directly; Chrome may ask once to allow access to the local network. To use the instance from another computer, publish it on your LAN with `IXORA_PUBLISH_ADDRESS=0.0.0.0` in `.env` and `docker compose up -d`, and add `http://<your-ip>:8000` instead. That traffic is plain HTTP, so sign-in keys and tokens cross the network in clear text: do this only on a network you trust.
2. To sign in there as your own Ixora user, turn on JWT for the OS in os.agno.com, then run `ixora control-plane connect` and give your user your os.agno.com email: [docs/auth/operations.md → Sign in from os.agno.com](docs/auth/operations.md#sign-in-from-osagnocom).

No CORS setup is needed. The default `CORS_ORIGINS=*` echoes any origin with credentials enabled. An explicit `CORS_ORIGINS` list locks the API down: it must then include every UI origin you use, and it blocks UI access from other LAN IPs or remapped ports.

## Sign in to a token-mode stack

`IXORA_AUTH=token` (the default) needs a credential on every request except the public paths (`/health`, `/auth/login`, `/auth/token`, and a few others). People sign in and receive 15-minute access JWTs. Machines use service-account tokens.

1. Invite the first admin inside the API container. It prints a one-time code:

   ```bash
   docker compose exec agentos-api python -m auth invite admin --role admin
   ```

2. Redeem the code with the CLI. It asks for a new password and stores a sign-in key:

   ```bash
   ixora instances add --id local --agentos-url http://localhost:8000 --invite <code>
   ```

3. Check access. `whoami` succeeds; the unauthenticated `curl` returns 401:

   ```bash
   ixora -i local whoami
   curl http://localhost:8000/auth/me
   ```

4. Store a connection:

   ```bash
   ixora -i local connections add acmedev --type ibmi --host db.example.com --user DEVUSER
   ```

An agent's manifest names the connection each of its sources runs on (`sources: {system: {type: ibmi, connection: acmedev}}`), or `ixora agents apply <dir> --connection system=acmedev` names it at apply. The source runs on that connection for every caller and for schedules.

To add people and machines:

- An admin invites others: `ixora users invite alice`.
- Any person mints a service account for CI, holding a role their own role covers: `ixora sa create ci-bot --role member --allow-privileged`. A role with write or delete scopes, `member` among them, needs `--allow-privileged`. An admin defines narrower roles with `ixora roles create`; a role of read and run scopes needs no flag.

Reference: [auth/README.md](auth/README.md) and [docs/agent-runtime/README.md](docs/agent-runtime/README.md).

## Extend the platform

Work from the code, not from a description of it. Before you add a component, read an existing one and copy its shape.

### Add an agent

A new agent is an `ixora/v3` manifest, not code: write an `agent.yaml` and apply it ([docs/agent-builder.md](docs/agent-builder.md); complete examples in the [Ixora cookbook](https://github.com/ixora-ai/cookbook)). An IBM i agent is always a manifest, and [ixora-ai/ibmi-examples](https://github.com/ixora-ai/ibmi-examples) holds the IBM i examples. `make examples` clones both repositories into `.examples/`, where the YAML test tier reads them. A code-defined agent is an agno `Agent` module for a new built-in component, and it must not carry `IBMiToolkit`: a code-defined agent has no connection to run IBM i calls on, so the run guard refuses its runs with 409 `agent_needs_conversion`. Do not copy `agents/ibmi_studio_agent.py`, which carries `IBMiToolkit` and is kept in no pack for a later Studio design.

1. Write `agents/<your_agent>.py` with an agno `Agent`. Keep `AGENT_ID` a plain module-level string: it names the agent and selects its instruction file.
2. Write the mission in `agents/instructions/<agent-id>.md`. See [docs/writing-agent-instructions.md](docs/writing-agent-instructions.md).
3. Declare the agent in a pack under `app/packs/catalog/`, copying the `agent(...)` entry in `app/packs/catalog/template.py`. A new pack goes in `ALL_PACKS` in `app/packs/catalog/__init__.py`; `app/packs/catalog/template.py` is a worked example. The pack must be selected in `app/config/deployments/full.yaml` (the default, `packs: all`, selects every pack).
4. Run `make manifest` to regenerate `app/config/deployments/manifest.json`.
5. Add it to [docs/agents.md](docs/agents.md) and to the artifact index in [docs/deployment.md](docs/deployment.md).

Patterns to follow:

- `collect_tools()` drops `None` entries, so optional tools such as `web_tools()` are safe to include unconditionally.
- `build_instructions(GUARDRAILS, FORMATTING, ..., agent_id=AGENT_ID)` loads the mission file and appends the shared blocks. The blocks live in `agents/utils/common.py`; [docs/agents.md](docs/agents.md) describes them.
- Model IDs come from `get_model()`. Never inline a model ID; the resolution order is in [docs/config.md](docs/config.md#model-selection).

### Add tools

1. Create or edit `tools/<domain>.yaml` (schema: `tools/sql-tools-config.schema.json`).
2. Regenerate the compiled registry:

   ```bash
   uv run python parse_mcp_tools.py
   ```

3. Grant the toolset to an agent: in a manifest, list it in a `prebuilt` entry of an `ibmi` source (`prebuilt: [{source: system, toolsets: [<toolset>]}]`); in a code-defined agent, `ixora_tools(["<toolset>"])`.

### Add a team

A new team is a team manifest (`kind: Team`) that names applied agents, applied with `ixora teams apply`. The instance ships no code-defined team; a pack can declare one with a `team(...)` entry, as `app/packs/catalog/template.py` shows. Both kinds: [docs/teams.md](docs/teams.md).

## Tests and checks

Always prefix Python commands with `uv run`.

Pick the test tier by what the code depends on:

| Tier | Directory | Needs |
|---|---|---|
| Pure logic | `tests/unit/` | Nothing |
| Routes and middleware | `tests/http/` | Nothing (`build_app` fixture) |
| Toolkit and preflight | `tests/tools/` | Nothing |
| Tool YAML | `tests/yaml/` | Nothing |
| Postgres, filesystem, external | `tests/integration/` | Postgres at `agentos-db:5432` |
| Component registry | `tests/registry/` | Postgres (runs with the integration job) |
| A real IBM i | `tests/live/` | `DB2i_HOST`, `DB2i_USER`, `DB2i_PASS` (auto-skips without them) |

The live tier reads `DB2i_*` for the tests only. The platform never reads IBM i credentials from the environment.

`make help` lists every target. The common ones:

```bash
make lint               # ruff format --check, ruff check, mypy
make test-unit
make test-integration   # needs Postgres
make test-cov           # 85% coverage gate
make reset-test-db      # drop and re-create agentos_test
```

Tests never read the repo-root `.env`. A test that needs a value sets it with `monkeypatch.setenv`.

CI (`.github/workflows/`) runs `ruff format --check`, `ruff check`, `mypy`, `make manifest-check`, `make manifest-schema-check`, `make sync-env-check`, and the unit, http, tools, yaml, integration and registry tiers. A change under `carbon-ui/` runs its type check and its tests.

Regenerate these after you edit their source. CI does not check them, so do it by hand:

| After editing | Run |
|---|---|
| `tools/*.yaml` | `uv run python parse_mcp_tools.py` |
| `pyproject.toml` dependencies | `uv lock`, then `./scripts/generate_requirements.sh`, then rebuild the image |

The pack manifest (`make manifest`), the manifest JSON Schema (`make manifest-schema`) and `example.env` (`make sync-env`, after a change to the typed config in `config/*.py`) are CI-checked: regenerate and commit them after a change.

Green tests are not verification. Check a change end to end against the running stack with the `ixora` CLI (`agents run`, `teams run`, `traces`, `sessions`).

## Conventions

- Python 3.12+, line length 88.
- Use the `gh` CLI for GitHub operations.
- Branch first; open a pull request with `gh pr create`. Run `make lint` before you push.
- Dependencies: `uv lock` updates `uv.lock` (CI installs from it). `./scripts/generate_requirements.sh` compiles `requirements.txt` (the image installs from it); pass `upgrade` to update everything. Then run `docker compose build agentos-api`.

### Frontend

```bash
cd carbon-ui && pnpm install && pnpm dev   # dev server on :3001
pnpm test                                  # vitest
```

### Scripts

| Script | Purpose |
|---|---|
| `scripts/venv_setup.sh` | Create a Python 3.12 venv with `uv` |
| `scripts/format.sh` | `ruff format` |
| `scripts/validate.sh` | `ruff check` and `mypy` |
| `scripts/generate_requirements.sh` | Compile `requirements.txt` from `pyproject.toml` |
| `scripts/sync_env_example.py` | Regenerate `example.env` (`make sync-env`) |
| `scripts/reset_test_db.sh` | Drop and re-create the test database (`make reset-test-db`) |
| `scripts/download-kb.sh` | Download the RAG knowledge-base snapshot (about 917 MB) |
| `scripts/download-models.sh` | Download the RAG embedding model (about 90 MB) |
| `scripts/build_image.sh` | Build the API image |
| `scripts/entrypoint.sh` | API container entrypoint |
| `scripts/wait_for_db.py` | `WAIT_FOR_DB` probe: blocks until Postgres accepts connections |
| `scripts/railway_up.sh` | Railway test deployment (internal testing only) |
| `scripts/rag_export_opensearch.py` | Export the OpenSearch index to JSONL |
