# Ixora Documentation

Ixora is a multi-agent AI platform for IBM i systems built on the [Agno AgentOS](https://docs.agno.com) framework. It provides specialized agents for security auditing, SQL Services operations, and knowledge retrieval — coordinated by teams and backed by a shared learning system that accumulates IBM i knowledge over time.

## System Overview

```
 User
  |
  v
+------------+     +----------------+     +---------------------------+
| Carbon UI  |---->| AgentOS API    |---->| Agents / Teams / Workflows|
| (Next.js)  |     | (FastAPI)      |     |                           |
| :3000      |     | :8000          |     |  components declared in   |
+------------+     +----------------+     |  app/packs/ catalog       |
                          |               +---------------------------+
                          |                           |
                          v                           v
                   +-------------+          +------------------------+
                   | PostgreSQL  |          | IBMiToolkit (in-process)|
                   | + pgvector  |          | Mapepire WebSocket     |
                   | :5432       |          | client (mapepire/)     |
                   +-------------+          +------------------------+
                                                     |
                                                     v
                                              +-----------+
                                              |  IBM i    |
                                              |  :8076    |
                                              +-----------+
```

There is no separate MCP container: every IBM i tool call runs inside the API process over the Mapepire protocol, on the stored connection bound to the calling agent's profile slot.

## Documentation

| Document | Description |
|----------|-------------|
| [Architecture](architecture.md) | System architecture, services, configuration, and data flow |
| [Agents](agents.md) | Agent pattern, instructions, base utilities, and agent inventory |
| [Teams](teams.md) | Team coordination, routing rules, and deep_copy pattern |
| [Workflows](workflows.md) | Multi-step workflow pipelines |
| [Learning](learning.md) | Two-tier learning system: shared knowledge base and agent learning machines |
| [Platform Skills](skills.md) | Versioned, user-scoped SKILL.md bundles uploaded to the stack for DB-backed agents |
| [Knowledge](knowledge.md) | Curated knowledge bases: loading, Railway deployment, adding new domains |
| [Docker Guide](docker-guide.md) | End-to-end local development with Docker/Podman: setup, profiles, auth, RAG, troubleshooting |
| [Deployment](deployment.md) | Component registry and dependency-aware deployment configuration |
| [Instances](instances.md) | Multi-instance AgentOS: config, routing, lifecycle |
| [Authentication](../auth/README.md) | Principals, access tokens, auth modes |
| [Agent runtime](agent-runtime/DECISIONS.md) | Connections, bindings, vault, manifest v2: decisions and threat model |
| [Writing Instructions](writing-agent-instructions.md) | Guide for authoring agent instruction markdown files |

## Getting Started

```bash
# Setup
./scripts/venv_setup.sh && source .venv/bin/activate
cp example.env .env  # Configure DB_*, ANTHROPIC_API_KEY

# Start dependencies
docker compose up -d agentos-db

# Run the API
uv run python -m app.main

# Or use the CLI
uv run python cli.py --agent assistant    # Run a single agent
uv run python cli.py --list               # List available agents
```
