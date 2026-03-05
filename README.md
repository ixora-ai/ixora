# iAssist

Multi-agent AI platform for IBM i systems, built with [AgentOS](https://docs.agno.com/agent-os/introduction) and the [IBM i MCP Server](https://github.com/IBM/ibmi-mcp-server).

[Agno Docs](https://docs.agno.com) · [Discord](https://agno.com/discord) · [IBM i MCP Server](https://github.com/IBM/ibmi-mcp-server)

---

![Architecture](docs/images/arch.png)

## Overview

iAssist helps IBM i teams get answers and take action faster by bringing key operational tasks into one AI assistant experience. It combines focused
assistants for areas like system health, security, and data, so teams can troubleshoot issues, run checks, and follow consistent workflows with less manual
effort. The goal is to reduce time spent hunting for information and make day-to-day IBM i operations more reliable and repeatable.

Under the hood, agents connect to your IBM i through the [IBM i MCP server](https://github.com/IBM/ibmi-mcp-server) and use the same SQL services and system interfaces you already rely on.

**What's included:**

- **28 agents** spanning database queries, performance monitoring, job management, security auditing, PTF tracking, IFS navigation, spool files, storage, backup/recovery, and more ([Agent Inventory](docs/agents.md))
- **5 coordinated teams** that automatically route your request to the right specialist — ask anything and the triage team figures out who should handle it ([Team Coordination](docs/teams.md))
- **3 multi-step workflows** for comprehensive investigations — performance triage, security compliance assessments, and full system health checks ([Workflow Design](docs/workflows.md))
- **RAG-powered documentation search** — semantic search across 118,000+ IBM i documentation chunks with 10 specialized retrieval tools ([RAG Integration](docs/rag-integration.md))
- **Shared learning** — agents remember what they discover about your system and build up IBM i knowledge over time ([Learning & Memory](docs/learning.md))
- **Flexible deployment** — deploy all agents or just the ones you need, with optional multi-instance support ([Deployment Config](docs/deployment.md))

## Documentation

| Document | Description |
|----------|-------------|
| [Architecture](docs/architecture.md) | System architecture, services, configuration, and data flow |
| [Agents](docs/agents.md) | Agent pattern, two-variant design, base utilities, and full agent inventory |
| [Teams](docs/teams.md) | Triage router, 4 sub-teams, coordination model, and deep_copy pattern |
| [Workflows](docs/workflows.md) | 3 multi-step workflows: performance, security, and health check |
| [RAG Integration](docs/rag-integration.md) | OpenSearch vector database, RAG API, 10 retrieval tools, and knowledge agent |
| [Learning](docs/learning.md) | Two-tier learning system: shared knowledge base and agent learning machines |
| [Deployment](docs/deployment.md) | Deployable artifact index and dependency-aware deployment configuration |
| [Instances](docs/instances.md) | Multi-instance AgentOS system: config, routing, lifecycle, and storage |

---

## Quick Start

### Prerequisites

- [Docker Desktop](https://www.docker.com/products/docker-desktop)
- [Anthropic API key](https://console.anthropic.com/settings/keys)
- An IBM i user profile with [Mapepire](https://ibm-d95bab6e.mintlify.app/quickstart) database server installed

### 1. Clone and configure
```sh
git clone https://github.com/ibmi-agi/ixora.git
cd ixora
cp example.env .env
```

### 2. Configure `.env`

Add your API keys and IBM i connection details:
```sh
# Required
ANTHROPIC_API_KEY=sk-ant-***

# IBM i connection
DB2i_HOST=your-ibmi-hostname
DB2i_USER=your-ibmi-user
DB2i_PASS=your-ibmi-password

# Optional
EXA_API_KEY=***          # Exa API key for web research (used by Pal)
```

### 3. Choose what gets deployed

Edit `app/config/deployments/full.yaml` to control what is registered in AgentOS:

```yaml
include_dependencies: true
agents:
  - ibmi-job-management
teams:
  - operations-team
workflows: []
```

- With `include_dependencies: true`, required dependencies are added automatically.
- Full reference: [Deployment Configuration](docs/deployment.md)
- Multi-instance setup: [Instances System](docs/instances.md)

### 4. Download RAG models (optional)

If you want to use the knowledge agent with IBM i documentation search:

```sh
./scripts/download-models.sh
```

This downloads the embedding model (~90MB) required for semantic search. See [RAG Integration](docs/rag-integration.md) for details.

### 5. Start locally
```sh
docker compose up -d --build
```

- **API**: http://localhost:8000
- **Docs**: http://localhost:8000/docs
- **Database**: localhost:5432
- **OpenSearch**: http://localhost:9200 (if RAG enabled)
- **RAG API**: http://localhost:8003 (if RAG enabled)

Optional multi-instance mode (single API process, multiple mounted AgentOS apps):

```sh
docker compose --profile multi up -d --build agentos-api-multi
```

- **Multi API**: http://localhost:8100
- **Instances index**: http://localhost:8100/instances

### 6. Connect to control plane

1. Open [os.agno.com](https://os.agno.com)
2. Click "Add OS" > "Local"
3. Enter `http://localhost:8000`

### 7. Connect to OpenAgent (experimental)

1. Clone [OpenAgent](https://github.com/ajshedivy/openagent)
2. Follow [Quickstart](https://github.com/ajshedivy/openagent?tab=readme-ov-file#quick-start) to run locally
3. Add the AgentOS endpoint to `opencode.json`:
```json
{
  "$schema": "https://opencode.ai/config.json",
  "provider": {
    "agentos": {
      "name": "AgentOS",
      "options": {
        "baseURL": "http://localhost:8000"
      }
    }
  }
}
```

![OpenAgent](docs/images/openagent.png)

---

## Common Tasks

### Add your own agent

1. Create `agents/my_agent.py`:
```python
from agno.agent import Agent
from agno.models.anthropic import Claude
from db.session import get_postgres_db

my_agent = Agent(
    id="my-agent",
    name="My Agent",
    model=Claude(id="claude-sonnet-4-5"),
    db=get_postgres_db(),
    instructions="You are a helpful assistant.",
)
```

2. Register in `app/deployment.py` + `app/config/deployments/full.yaml` to make it selectable for deployment.

3. Restart: `docker compose restart`

### Add tools to an agent

Agno includes 100+ tool integrations. See the [full list](https://docs.agno.com/tools/toolkits).
```python
from agno.tools.slack import SlackTools

my_agent = Agent(
    ...
    tools=[SlackTools()],
)
```

### Add dependencies

1. Edit `pyproject.toml`
2. Regenerate requirements: `./scripts/generate_requirements.sh`
3. Rebuild: `docker compose up -d --build`

---

## Local Development

```sh
# Install uv
curl -LsSf https://astral.sh/uv/install.sh | sh

# Setup environment
./scripts/venv_setup.sh
source .venv/bin/activate

# Start PostgreSQL (required)
docker compose up -d agentos-db

# Run the app
python -m app.main
```

### Regenerate toolsets.json

After adding or editing tool YAML files in `tools/`, regenerate the consolidated toolset mapping:

```sh
python parse_mcp_tools.py
```

---

## Environment Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `ANTHROPIC_API_KEY` | Yes | - | Anthropic API key |
| `DB2i_HOST` | Yes | - | IBM i hostname or IP address |
| `DB2i_USER` | Yes | - | IBM i user profile |
| `DB2i_PASS` | Yes | - | IBM i password |
| `EXA_API_KEY` | No | - | Exa API key for web research |
| `RAG_API_URL` | No | `http://localhost:8003` | RAG API endpoint (CLI/local dev). Docker always uses `http://rag-api:8000` internally regardless of this value. |
| `RAG_API_TIMEOUT` | No | `120` | RAG API request timeout in seconds |
| `DB_HOST` | No | `localhost` | PostgreSQL host |
| `DB_PORT` | No | `5432` | PostgreSQL port |
| `DB_USER` | No | `ai` | PostgreSQL user |
| `DB_PASS` | No | `ai` | PostgreSQL password |
| `DB_DATABASE` | No | `ai` | PostgreSQL database name |
| `DATA_DIR` | No | `/data` | Directory for DuckDB storage |
| `RUNTIME_ENV` | No | `prd` | Set to `dev` for auto-reload |

---

## Learn More

- [IBM i MCP Server](https://github.com/IBM/ibmi-mcp-server)
- [Agno Documentation](https://docs.agno.com)
- [AgentOS Documentation](https://docs.agno.com/agent-os/introduction)
- [Tools & Integrations](https://docs.agno.com/tools/toolkits)
- [Discord Community](https://agno.com/discord)
