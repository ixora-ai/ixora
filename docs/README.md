# ixora platform docs

ixora is an open source, self-hostable agent runtime for databases, including IBM i, built on [Agno AgentOS](https://docs.agno.com). These docs are for contributors and operators of the platform. To set up a local stack, start with [CONTRIBUTING.md](../CONTRIBUTING.md).

## System overview

```text
carbon-ui (:3000) ──▶ agentos-api (:8000) ──Mapepire (:8076)──▶ IBM i
                          │   └── Toolbox child process ──▶ Postgres, MySQL, SQLite, …
                          ▼
                   agentos-db (:5432)
                   Postgres + pgvector
```

- Agents are `ixora/v3` manifests stored on the instance. Each one names its database sources and the stored connection each source runs on. `agentos-api` also loads the knowledge bases from the packs in `app/packs/`.
- An IBM i tool call runs inside the API process (`IBMiToolkit`, Mapepire client in `mapepire/`). Every other source type runs in an MCP Toolbox child process that the API starts for the agent (`toolbox/`). Each call runs on the connection of the agent's source.

## Run and operate

| Doc | Covers |
|---|---|
| [Install](install.md) | Installing with a coding agent or by hand, and the first steps after it |
| [Docker guide](docker-guide.md) | Local stack on Docker or Podman, compose profiles, troubleshooting |
| [Configuration](config.md) | Every environment variable, and model selection |
| [Architecture](architecture.md) | Services, IBM i execution, tool pipeline, storage, boot migration, auth flow |
| [Deployment](deployment.md) | Pack selection and the deployable artifact index |
| [Multiple systems and instances](federation.md) | Working across several databases or instances |
| [RAG pipeline](rag-integration.md) | The optional OpenSearch documentation index (`rag` profile). No deployed agent uses it |
| [Railway](railway.md) | Internal test deployment only |
| [Ixora on agno 3.3.6](release-notes/agno-3.3.6.md) | Tasks that continue after an approval, database credentials kept out of component configs, and the new agno routes that Ixora refuses |
| [Ixora on agno 3.3.5](release-notes/agno-3.3.5.md) | One `run_agent` and `run_team` over MCP with a `background` option, `get_run`, MCP Tasks, approval prompts in the client, and the async tools that are gone |
| [Ixora on agno 3.3.3](release-notes/agno-3.3.3.md) | The scheduler's service account, Source editing and the GitHub and Slack Sources, Routine skills, Goal archives that take their Routines, Ixora Assistant's notebook per person, MCP runs that outlive their call, and Slack thread follow-ups and background results |
| [Upgrade to agno 3.3](release-notes/agno-3.3.md) | The one-way database migration, Product to Goal, the scope changes, and what to check after the upgrade |
| [Move from the 0.x preview to v1](release-notes/v1.md) | What changed in v1, and how to replace a preview stack with a v1 instance (there is no in-place upgrade) |

## Security and the agent runtime

| Doc | Covers |
|---|---|
| [Auth, connections and the vault](auth/README.md) | Start here: architecture, request flow, operations, security model, reference |
| [Authentication](../auth/README.md) | Principals, roles, credentials, route scopes, refusals, the audit trails |
| [Agent runtime](agent-runtime/README.md) | Connections, sources, one tool call, exploration, runs and schedules |
| [Vault](agent-runtime/vault.md) | Encrypted secrets, the key file, rotation, backup, threat model |
| [Decision log](agent-runtime/DECISIONS.md) | Why the agent runtime works the way it does |

## Build agents

| Doc | Covers |
|---|---|
| [Agents](agents.md) | Ixora Assistant, the IBM i example agents, code-defined agents, approval mode |
| [Agent design](AGENT_DESIGN.md) | Where knowledge goes, tool allocation, when to add an agent or team |
| [Building agents](agent-builder.md) | Manifest agents: format, database sources, apply, versions, SQL tool YAML |
| [SQL services](sql-services.md) | Snapshot of IBM i SQL services and which tools use them |
| [Teams](teams.md) | Team manifests and the IBM i team example |
| [Registry](registry.md) | The Agno registry for DB-backed components |
| [Platform skills](skills.md) | SKILL.md bundles stored on the instance: scopes (builtin, instance, personal), name resolution, secret scan |
| [Interfaces](interfaces.md) | Slack bots: one per agent or team, who a Slack message runs as, setup |
| [File systems](filesystems.md) | Files a manifest agent keeps across runs: the Company files and agent, user or shared stores; when to use memory instead |
| [Toolkits](toolkits.md) | External MCP servers stored on the instance: scopes, credential lending, URL rule |
| [Knowledge](knowledge.md) | Curated knowledge bases |
| [Learning](learning.md) | The shared learning system |
| [Writing instructions](writing-agent-instructions.md) | How to write an agent's mission file |

## Run the API outside Docker

The stack normally runs in compose. To run only the API on the host against the compose database:

```bash
./scripts/venv_setup.sh && source .venv/bin/activate
docker compose up -d agentos-db
DB_HOST=localhost uv run uvicorn app.main:app --port 8000
```

The API reads `.env` from the working directory. Set `IXORA_VAULT_KEY_FILE` to a path the host can use: any writable path while the vault is empty, or a copy of the stack's key file once it holds secrets. See [vault.md](agent-runtime/vault.md).
