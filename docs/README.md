# Ixora Documentation

Ixora is a multi-agent AI platform for IBM i systems built on the [Agno AgentOS](https://docs.agno.com) framework. It provides 16 specialized agents, 4 coordinated sub-teams, and 3 multi-step workflows for database queries, performance monitoring, security auditing, PTF management, and system navigation — all backed by a shared learning system that accumulates IBM i knowledge over time.

## System Overview

```
 User
  |
  v
+------------+     +----------------+     +---------------------------+
| Agent UI   |---->| AgentOS API    |---->| Agents / Teams / Workflows|
| (Next.js)  |     | (FastAPI)      |     |                           |
| :3000      |     | :8000          |     |  16 agents, 4 sub-teams,  |
+------------+     +----------------+     |  3 workflows, 1 triage    |
                          |               +---------------------------+
                          |                           |
                          v                           v
                   +-------------+          +------------------+
                   | PostgreSQL  |          | IBM i MCP Server |
                   | + pgvector  |          | (Node.js)        |
                   | :5432       |          | :3010            |
                   +-------------+          +------------------+
                                                     |
                                                     v
                                              +-----------+
                                              |  IBM i    |
                                              |  System   |
                                              +-----------+
```

## Documentation

| Document | Description |
|----------|-------------|
| [Architecture](architecture.md) | System architecture, services, configuration, and data flow |
| [Deployment](deployment.md) | Deployable artifact index and dependency-aware deployment configuration |
| [Instances](instances.md) | Multi-instance AgentOS system: config, routing, lifecycle, and storage behavior |
| [Agents](agents.md) | Agent pattern, two-variant design, base utilities, and full agent inventory |
| [Teams](teams.md) | Triage router, 4 sub-teams, coordination model, and deep_copy pattern |
| [Workflows](workflows.md) | 3 multi-step workflows: performance, security, and health check |
| [Learning](learning.md) | Two-tier learning system: shared knowledge base and agent learning machines |
| [Authentication](../auth/README.md) | API key auth, multi-user IBM i auth, connection management |
| [Changelog](changelog.md) | What changed on the `feat/more-agents-and-workflows` branch |

## Getting Started

Quick start:

```bash
# Setup
./scripts/venv_setup.sh && source .venv/bin/activate
cp example.env .env  # Configure DB2i_*, DB_*, ANTHROPIC_API_KEY

# Start dependencies
docker compose up -d agentos-db ibmi-mcp-server

# Run the API
python -m app.main

# Or use the CLI
python cli.py --agent text2sql --prompt "What tables are in QIWS?"
python cli.py --agent ibmi-team  # Full triage team
```
