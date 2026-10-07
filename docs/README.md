# ixora platform docs

ixora is a multi-agent platform for IBM i, built on [Agno AgentOS](https://docs.agno.com). These docs are for contributors and operators of the platform. To set up a local stack, start with [CONTRIBUTING.md](../CONTRIBUTING.md).

## System overview

```text
carbon-ui (:3000) ──▶ agentos-api (:8000) ──Mapepire (:8076)──▶ IBM i
                          │
                          ▼
                   agentos-db (:5432)
                   Postgres + pgvector
```

- `agentos-api` loads agents, teams and workflows from the packs in `app/packs/`.
- There is no MCP container. Every IBM i tool call runs inside the API process (`IBMiToolkit`, Mapepire client in `mapepire/`), on the stored connection bound to the agent's profile slot, or on the caller's default connection.

## Run and operate

| Doc | Covers |
|---|---|
| [Docker guide](docker-guide.md) | Local stack on Docker or Podman, compose profiles, troubleshooting |
| [Configuration](config.md) | Every environment variable, and model selection |
| [Architecture](architecture.md) | Services, IBM i execution, tool pipeline, storage, boot migration, auth flow |
| [Deployment](deployment.md) | Pack selection and the deployable artifact index |
| [Instances](instances.md) | Several AgentOS apps under one server (`app.multi_main`) |
| [Multiple systems and instances](federation.md) | Working across several IBM i systems or instances |
| [RAG pipeline](rag-integration.md) | The optional OpenSearch documentation index (`rag` profile). No deployed agent uses it |
| [Railway](railway.md) | Internal test deployment only |
| [Release note: Mapepire execution](release-notes/mapepire-backend.md) | What changed when IBM i execution moved into the API, and what to do after upgrading |
| [Release note: roles, audit trail, MCP](release-notes/roles-audit-mcp.md) | What changed with agno 3.1 roles, service-account roles, the audit trail and `ixora mcp add`, and how a running instance upgrades |

## Security and the agent runtime

| Doc | Covers |
|---|---|
| [Auth, connections and the vault](auth/README.md) | Start here: architecture, request flow, operations, security model, reference |
| [Authentication](../auth/README.md) | Principals, roles, credentials, route scopes, refusals, the audit trails |
| [Agent runtime](agent-runtime/README.md) | Connections, profile slots, bindings, default connections, exploration |
| [Vault](agent-runtime/vault.md) | Encrypted secrets, the key file, rotation, backup, threat model |
| [Decision log](agent-runtime/DECISIONS.md) | Why the agent runtime works the way it does |

## Build agents

| Doc | Covers |
|---|---|
| [Agents](agents.md) | Agent pattern, shared instruction blocks, inventory |
| [Agent design](AGENT_DESIGN.md) | Where knowledge goes, tool allocation, when to add an agent or team |
| [Building agents](agent-builder.md) | Manifest agents: format, apply, versions, SQL tool YAML |
| [SQL services](sql-services.md) | Snapshot of IBM i SQL services and which tools use them |
| [Teams](teams.md) | Team coordination and routing |
| [Workflows](workflows.md) | Multi-step workflow pipelines |
| [Registry](registry.md) | The Agno registry for DB-backed components |
| [Platform skills](skills.md) | SKILL.md bundles stored on the instance: scopes (builtin, instance, personal), name resolution, secret scan |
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
