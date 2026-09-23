# ixora

Multi-agent AI platform for IBM i systems, built with [AgentOS](https://docs.agno.com/agent-os/introduction) and connected to Db2 for i over [Mapepire](https://mapepire.github.io/).

[Agno Docs](https://docs.agno.com) · [Discord](https://agno.com/discord) · [Mapepire](https://mapepire.github.io/)

---

![Architecture](docs/images/arch.png)

## Overview

ixora helps IBM i teams get answers and take action faster by bringing key operational tasks into one AI assistant experience. It combines focused
assistants for areas like system health, security, and data, so teams can troubleshoot issues, run checks, and follow consistent workflows with less manual
effort. The goal is to reduce time spent hunting for information and make day-to-day IBM i operations more reliable and repeatable.

Under the hood, agents connect to your IBM i directly from the API process over the [Mapepire](https://mapepire.github.io/) protocol (port 8076) and use the same SQL services and system interfaces you already rely on. There is no separate MCP container: the stack is the UI, the API, and Postgres.

**What's included:**

- **4 agents** for IBM i operations, security auditing, system administration, and documentation search — plus archived experimental agents in `_archive/` ([Agent Inventory](docs/agents.md))
- **1 coordinated team** that routes requests to the right specialist ([Team Coordination](docs/teams.md))
- **1 multi-step workflow** for comprehensive security assessments ([Workflow Design](docs/workflows.md))
- **RAG-powered documentation search** across 118,000+ IBM i documentation chunks with 11 retrieval endpoints ([RAG Integration](docs/rag-integration.md))
- **Two-tier learning system** — agents remember discoveries and build IBM i knowledge over time ([Learning & Memory](docs/learning.md))
- **Sign-in, service accounts, and stored IBM i connections** — people sign in for short-lived access tokens and mint service accounts for CI and products; each agent runs on the IBM i connection bound to it, passwords encrypted in the vault ([Auth](auth/README.md), [Agent runtime](docs/agent-runtime/DECISIONS.md))
- **Flexible deployment** — Docker Compose profiles for RAG and multi-instance ([Deployment Config](docs/deployment.md))

## Documentation

| Document | Description |
|----------|-------------|
| [Architecture](docs/architecture.md) | System architecture, services, configuration, and data flow |
| [Agents](docs/agents.md) | Agent pattern, two-variant design, base utilities, and full agent inventory |
| [Teams](docs/teams.md) | Triage router, 4 sub-teams, coordination model, and deep_copy pattern |
| [Workflows](docs/workflows.md) | Multi-step security-assessment workflow and how to add your own |
| [RAG Integration](docs/rag-integration.md) | OpenSearch vector database, RAG API, 10 retrieval tools, and knowledge agent |
| [Learning](docs/learning.md) | Two-tier learning system: shared knowledge base and agent learning machines |
| [Deployment](docs/deployment.md) | Deployable artifact index and dependency-aware deployment configuration |
| [Instances](docs/instances.md) | Multi-instance AgentOS system: config, routing, lifecycle, and storage |

---

## Quick Start

### Prerequisites

- [Docker](https://www.docker.com/products/docker-desktop) or [Podman](https://podman.io/)
- [Anthropic API key](https://console.anthropic.com/settings/keys)
- IBM i system with [Mapepire](https://mapepire.github.io/)

### Get running

1. **Clone and configure**
   ```sh
   git clone https://github.com/ibmi-agi/ixora.git && cd ixora
   cp example.env .env
   # Edit .env — set ANTHROPIC_API_KEY (and IXORA_AUTH=none for single-developer work)
   ```

2. **Start the stack**
   ```sh
   docker compose up -d
   ```

3. **Open the UI** at [localhost:3000](http://localhost:3000) — add endpoint `localhost:8000`

4. **Add an IBM i connection and bind it** with the `ixora` CLI: `ixora connections add --host <host> --user <USER>`, then `ixora agents bind <agent> <connection>`

See [CONTRIBUTING.md](CONTRIBUTING.md) for connecting os.agno.com, enabling auth, the RAG pipeline, and extending the stack.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for the full developer setup guide — architecture overview, auth testing, RAG pipeline, adding agents/tools/teams, and development workflow.

---

## Environment Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `ANTHROPIC_API_KEY` | Yes | - | Anthropic API key |
| `IXORA_AUTH` | No | `token` | `token`: people sign in for short-lived access tokens and machines use service-account tokens (`auth/README.md`); `none` runs every request as the local admin (local development only) |
| `IXORA_VAULT_KEY_FILE` | No | `/data/ixora-vault.key` | Vault key file for stored IBM i passwords and instance secrets |
| `PARALLEL_API_KEY` | No | - | Parallel.ai API key — raises rate limit for the `query_web` sub-agent (keyless fallback when unset) |
| `RAG_API_URL` | No | `http://rag-api:8000` | RAG API endpoint. Defaults to the in-Docker service address; override to `http://localhost:8003` for CLI/local dev. |
| `RAG_API_TIMEOUT` | No | `30` | RAG API request timeout in seconds |
| `DB_HOST` | No | `localhost` | PostgreSQL host |
| `DB_PORT` | No | `5432` | PostgreSQL port |
| `DB_USER` | No | `ai` | PostgreSQL user |
| `DB_PASS` | No | `ai` | PostgreSQL password |
| `DB_DATABASE` | No | `ai` | PostgreSQL database name |
| `DATA_DIR` | No | `/data` | Directory for DuckDB storage |
| `RUNTIME_ENV` | No | `prd` | Set to `dev` for auto-reload |

---

## Learn More

- [Mapepire](https://mapepire.github.io/)
- [Agno Documentation](https://docs.agno.com)
- [AgentOS Documentation](https://docs.agno.com/agent-os/introduction)
- [Tools & Integrations](https://docs.agno.com/tools/toolkits)
- [Discord Community](https://agno.com/discord)
