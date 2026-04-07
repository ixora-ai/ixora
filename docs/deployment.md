# Deployment Configuration

This document is the deployment reference for Ixora. It indexes all deployable artifacts and explains how to control what is loaded into AgentOS.

## Files and Runtime Inputs

| Artifact | Path | Purpose |
|---|---|---|
| Component registry | `app/registry.py` | Single source of truth for component specs and dependencies |
| Deployment resolver | `app/deployment.py` | YAML config parsing, dependency resolution, and component loading |
| Deployment config | `app/config/deployments/full.yaml` | Admin-controlled selection of agents, teams, workflows, and knowledge |
| AgentOS bootstrap | `app/main.py` | Loads resolved deployment selection and registers with AgentOS |
| AgentOS factory | `app/factory.py` | `create_agent_os()` — builds AgentOS instance from deployment config |
| Multi-instance bootstrap | `app/multi_main.py` | Mounts multiple AgentOS apps in one FastAPI parent app |
| Multi-instance config | `app/config/instances.yaml` | Defines mounted instances and per-instance deployment config paths |
| Config override env var | `IAASSIST_DEPLOYMENT_CONFIG` | Optional path to an alternate deployment YAML |
| Multi-config override env var | `IAASSIST_INSTANCES_CONFIG` | Optional path to an alternate instances YAML |

## How Selection Works

1. `app/main.py` calls `create_agent_os()` from `app/factory.py`.
2. Factory calls `load_deployment_selection(...)` from `app/deployment.py`.
3. Resolver reads `app/config/deployments/full.yaml` (or the path in `IAASSIST_DEPLOYMENT_CONFIG`).
4. Resolver validates keys against the registry in `app/registry.py`.
5. If `include_dependencies: true`, dependency closure is added automatically.
6. Resolved objects are loaded via `importlib` and registered into AgentOS.

## Single Source of Truth for Agent IDs

Agent deployment keys are derived from each module's `AGENT_ID` constant via AST parsing (no import required). The registry in `app/registry.py` extracts these at startup:

- `_agent_key()` reads `AGENT_ID` from agent module source
- `_workflow_key()` reads `WORKFLOW_ID` from workflow module source
- Team and knowledge keys are explicit in the registry

Changing an agent's `AGENT_ID` updates its deployment key automatically.

## Deployment YAML Schema

`app/config/deployments/full.yaml` supports these top-level keys:

- `include_dependencies`: `true` or `false`
- `agents`: list of keys, `all`, or `null`
- `teams`: list of keys, `all`, or `null`
- `workflows`: list of keys, `all`, or `null`
- `knowledge`: list of keys, `all`, or `null`

Current default:

```yaml
include_dependencies: true
agents: all
teams: all
workflows: all
knowledge: all
```

## Artifact Index

<!-- When adding components, update the tables below and app/registry.py -->

### Agents

| Key | Module | Object | Dependencies |
|---|---|---|---|
| `ibmi-security-assistant` | `agents.security_assistant` | `security_assistant` | `knowledge:ibmi-knowledge`, `knowledge:security-knowledge` |
| `ibmi-knowledge-agent` | `agents.knowledge_agent` | `knowledge_agent` | — |
| `ibmi-system-health` | `agents.system_health` | `system_health_agent` | — |
| `ibmi-db-explorer` | `agents.db_explorer` | `db_explorer_agent` | — |
| `ibmi-db-performance` | `agents.db_performance` | `db_performance_agent` | — |
| `ibmi-work-management` | `agents.work_management` | `work_management_agent` | — |
| `ibmi-system-config` | `agents.system_config` | `system_config_agent` | — |
| `ibmi-sql-service-guide` | `agents.sql_service_guide` | `sql_service_guide_agent` | — |
| `ibmi-text2sql` | `agents.text2sql` | `text2sql_agent` | — |

### Teams

| Key | Module | Object | Dependencies |
|---|---|---|---|
| `ibmi-team` | `teams.ibmi_team` | `ibmi_team` | `agents:ibmi-security-assistant`, `agents:ibmi-system-health`, `agents:ibmi-db-explorer`, `agents:ibmi-db-performance`, `agents:ibmi-work-management`, `agents:ibmi-system-config`, `agents:ibmi-sql-service-guide`, `agents:ibmi-text2sql`, `agents:ibmi-knowledge-agent`, `knowledge:ibmi-knowledge`, `knowledge:security-knowledge` |
| `multi-system-security` | `teams.multi_system_security` | `multi_system_security_team` | `agents:ibmi-security-assistant`, `knowledge:security-knowledge` |

### Workflows

| Key | Module | Object |
|---|---|---|
| `security-assessment-v2` | `workflows.security_assessment` | `security_assessment` |

### Knowledge

| Key | Module | Object |
|---|---|---|
| `ibmi-knowledge` | `agents.learn` | `ibmi_knowledge` |
| `security-knowledge` | `knowledge.security.knowledge_base` | `security_knowledge` |

## Configuration Examples

### Deploy only the team (auto-resolves agent + knowledge dependencies)

```yaml
include_dependencies: true
agents: []
teams:
  - ibmi-team
workflows: []
knowledge: []
```

### Deploy only standalone agents (no team, no workflow)

```yaml
include_dependencies: true
agents:
  - ibmi-system-health
  - ibmi-knowledge-agent
teams: []
workflows: []
knowledge: []
```

### Strict mode — explicit dependency declaration

```yaml
include_dependencies: false
agents:
  - ibmi-security-assistant
teams: []
workflows: []
knowledge:
  - ibmi-knowledge
  - security-knowledge
```

If required dependencies are missing in strict mode, startup fails with a validation error.

### Disable an entire category

```yaml
include_dependencies: true
agents: all
teams: null
workflows: null
knowledge: all
```

## Multi-Instance Deployment

The multi-instance system mounts several AgentOS apps under one FastAPI parent. Each instance has its own deployment config and mount path.

Currently one instance is configured in `app/config/instances.yaml`:

```yaml
instances:
  - id: full
    name: Ixora
    mount_path: /full
    deployment_config: app/config/deployments/full.yaml
```

Additional instances can be added by creating a deployment YAML and adding an entry to `instances.yaml`.

Start command:

```bash
uvicorn app.multi_main:app --host 0.0.0.0 --port 8100 --reload
```

## Storage Architecture (Shared Across Instances)

All instances share the same storage backend:

- Same Postgres connection (`DB_*` env vars via `db/url.py`)
- Same AgentOS DB identity (`db/session.py` uses `DB_ID = "agentos-db"`)
- Same shared knowledge tables for IBM i learned knowledge

Instance boundaries are logical routing/deployment boundaries, not storage boundaries.

## Operational Notes

- If deployment config file is missing, resolver falls back to built-in defaults.
- Unknown keys fail fast at startup with available-key hints.
- `all` is resolved using stable deployment order from the registry.
- Changing deployment config requires restarting the API service.

## Verify Effective Deployment

```bash
uv run python - <<'PY'
from app.deployment import resolve_deployment_plan
plan = resolve_deployment_plan("app/config/deployments/full.yaml")
for kind, keys in plan.selected_keys.items():
    print(kind, len(keys))
    for key in keys:
        print(f"  - {key}")
PY
```
