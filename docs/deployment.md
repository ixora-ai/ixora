# Deployment Configuration

This document is the deployment reference for iAssist. It indexes all deployable artifacts and explains how to control what is loaded into AgentOS.

## Files and Runtime Inputs

| Artifact | Path | Purpose |
|---|---|---|
| Deployment config | `app/config/deployments/full.yaml` | Admin-controlled selection of agents, teams, workflows, and knowledge |
| Deployment resolver | `app/deployment.py` | Registry, dependency resolution, validation, and component loading |
| AgentOS bootstrap | `app/main.py` | Loads resolved deployment selection and registers with AgentOS |
| Multi-instance bootstrap | `app/multi_main.py` | Mounts multiple AgentOS apps in one FastAPI parent app |
| Multi-instance config | `app/config/instances.yaml` | Defines mounted instances and per-instance deployment config paths |
| Config override env var | `IAASSIST_DEPLOYMENT_CONFIG` | Optional path to an alternate deployment YAML |
| Multi-config override env var | `IAASSIST_INSTANCES_CONFIG` | Optional path to an alternate instances YAML |

## How Selection Works

1. `app/main.py` calls `load_deployment_selection(...)` from `app/deployment.py`.
2. Resolver reads `app/config/deployments/full.yaml` (or the path in `IAASSIST_DEPLOYMENT_CONFIG`).
3. Resolver validates keys against registry indexes.
4. If `include_dependencies: true`, dependency closure is added automatically.
5. Resolved objects are loaded and registered into AgentOS.

## Multi-Instance Deployment

The multi-instance system mounts several AgentOS apps under one FastAPI parent:

- `/full`
- `/operations`
- `/security`

Each instance has:

- its own deployment config (`deployment_config`)
- its own mounted path (`mount_path`)
- optional per-instance flags (`tracing`, `enable_mcp_server`)

The parent app exposes:

- `GET /instances` — resolved instance metadata + selected component keys
- `GET /healthz` — basic health status

Start command:

```bash
uvicorn app.multi_main:app --host 0.0.0.0 --port 8100 --reload
```

Example Docker Compose profile:

```bash
docker compose --profile multi up -d --build agentos-api-multi
```

## Storage Architecture (Shared Across Instances)

All instances share the same storage backend by design:

- Same Postgres connection (`DB_*` env vars via `db/url.py`)
- Same AgentOS DB identity (`db/session.py` uses `DB_ID = \"agentos-db\"`)
- Same shared knowledge tables for IBM i learned knowledge (`ibmi_learned_knowledge`, `ibmi_learned_contents`)
- Same Pal and knowledge-agent backing tables when those components are enabled

Implication:

- AgentOS instance boundaries are logical routing/deployment boundaries, not storage boundaries.
- A component included in multiple instances reads/writes the same underlying data.
- This is intentional for centralized memory and consistent analytics across instances.

## Single Source of Truth for Agent IDs

For IBM i agents, deployment keys come from each module’s `AGENT_ID` constant.

- Deployment registry derives agent keys from module constants.
- Team dependencies are defined by module references and resolved to current `AGENT_ID` keys.
- Changing an IBM i agent’s `AGENT_ID` updates deployment key usage without duplicating the ID across multiple maps.

Special cases:

- `pal` and `knowledge-agent` use explicit keys in deployment registry.
- Workflow keys currently use explicit fallback keys in deployment registry.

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

### Agents

| Key | Module | Object | Default Dependencies |
|---|---|---|---|
| `pal` | `agents.pal` | `pal` | `knowledge:pal-knowledge` |
| `knowledge-agent` | `agents.knowledge_agent` | `knowledge_agent` | - |
| `ibmi-application-services` | `agents.application_agent` | `application_agent` | `knowledge:ibmi-knowledge` |
| `ibmi-backup-recovery` | `agents.backup_agent` | `backup_agent` | `knowledge:ibmi-knowledge` |
| `ibmi-communication` | `agents.communication_agent` | `communication_agent` | `knowledge:ibmi-knowledge` |
| `ibmi-db-application` | `agents.db_application_agent` | `db_application_agent` | `knowledge:ibmi-knowledge` |
| `ibmi-db-performance` | `agents.db_performance_agent` | `db_performance_agent` | `knowledge:ibmi-knowledge` |
| `ibmi-db-utility` | `agents.db_utility_agent` | `db_utility_agent` | `knowledge:ibmi-knowledge` |
| `ibmi-ifs-navigator` | `agents.ifs_agent` | `ifs_agent` | `knowledge:ibmi-knowledge` |
| `ibmi-job-management` | `agents.job_agent` | `job_agent` | `knowledge:ibmi-knowledge` |
| `ibmi-journal-inspector` | `agents.journal_agent` | `journal_agent` | `knowledge:ibmi-knowledge` |
| `ibmi-message-queue` | `agents.message_queue_agent` | `message_queue_agent` | `knowledge:ibmi-knowledge` |
| `ibmi-migration` | `agents.migration_agent` | `migration_agent` | `knowledge:ibmi-knowledge` |
| `ibmi-mirror` | `agents.mirror_agent` | `mirror_agent` | `knowledge:ibmi-knowledge` |
| `ibmi-object-navigator` | `agents.object_agent` | `object_agent` | `knowledge:ibmi-knowledge` |
| `ibmi-performance-monitor` | `agents.performance_agent` | `performance_agent` | `knowledge:ibmi-knowledge` |
| `ibmi-ptf-management` | `agents.ptf_agent` | `ptf_agent` | `knowledge:ibmi-knowledge` |
| `ibmi-sample` | `agents.sample_data_agent` | `sample_agent` | `knowledge:ibmi-knowledge` |
| `ibmi-security-assessment` | `agents.security_assessment_agent` | `security_assessment_agent` | `knowledge:ibmi-knowledge` |
| `ibmi-security-remediation` | `agents.security_remediation_agent` | `security_remediation_agent` | `knowledge:ibmi-knowledge` |
| `ibmi-skills` | `agents.skills_agent` | `skills_agent` | - |
| `ibmi-spool-management` | `agents.spool_agent` | `spool_agent` | `knowledge:ibmi-knowledge` |
| `ibmi-storage` | `agents.storage_agent` | `storage_agent` | `knowledge:ibmi-knowledge` |
| `ibmi-sysadmin` | `agents.sysadmin_agent` | `sysadmin_agent` | `knowledge:ibmi-knowledge` |
| `ibmi-system-config` | `agents.system_config_agent` | `system_config_agent` | `knowledge:ibmi-knowledge` |
| `ibmi-system-health` | `agents.system_health_agent` | `system_health_agent` | `knowledge:ibmi-knowledge` |
| `ibmi-text2sql` | `agents.text2sql_agent` | `text2sql_agent` | `knowledge:ibmi-knowledge` |
| `ibmi-library-list-ops` | `agents.library_list_security_agent` | `library_list_agent` | `knowledge:ibmi-knowledge` |

### Teams

| Key | Module | Object | Dependencies |
|---|---|---|---|
| `ibmi-team` | `teams.ibmi_team` | `ibmi_team` | `teams:security-team`, `teams:operations-team`, `teams:database-team`, `teams:navigation-team`, `agents:ibmi-sample`, `workflows:security-compliance`, `workflows:performance-investigation`, `workflows:system-health-check`, `knowledge:ibmi-knowledge` |
| `security-team` | `teams.security_team` | `security_team` | `agents:ibmi-security-assessment`, `agents:ibmi-security-remediation`, `agents:ibmi-library-list-ops` |
| `operations-team` | `teams.operations_team` | `operations_team` | `agents:ibmi-performance-monitor`, `agents:ibmi-ptf-management`, `agents:ibmi-job-management`, `agents:ibmi-system-health` |
| `database-team` | `teams.database_team` | `database_team` | `agents:ibmi-text2sql`, `agents:ibmi-sysadmin` |
| `navigation-team` | `teams.navigation_team` | `navigation_team` | `agents:ibmi-object-navigator`, `agents:ibmi-ifs-navigator`, `agents:ibmi-message-queue`, `agents:ibmi-journal-inspector` |

### Workflows

| Key | Module | Object |
|---|---|---|
| `security-compliance` | `workflows.security_compliance` | `security_compliance` |
| `performance-investigation` | `workflows.performance_investigation` | `performance_investigation` |
| `system-health-check` | `workflows.system_health_check` | `system_health_check` |

### Knowledge Objects

| Key | Module | Object |
|---|---|---|
| `pal-knowledge` | `agents.pal` | `pal_knowledge` |
| `ibmi-knowledge` | `agents.learn` | `ibmi_knowledge` |

## Configuration Examples

### Deploy only operations team and required dependencies

```yaml
include_dependencies: true
agents: []
teams:
  - operations-team
workflows: []
knowledge: []
```

### Deploy only standalone agents

```yaml
include_dependencies: true
agents:
  - ibmi-job-management
  - ibmi-system-health
teams: []
workflows: []
knowledge: []
```

### Strict mode with explicit dependency declaration

```yaml
include_dependencies: false
agents:
  - ibmi-job-management
  - ibmi-system-health
teams:
  - operations-team
workflows: []
knowledge:
  - ibmi-knowledge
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

### Multi-instance config example

```yaml
default_instance: full
redirect_root_to_default: true
instances:
  - id: full
    name: iAssist Full
    mount_path: /full
    deployment_config: app/config/deployments/full.yaml
  - id: operations
    name: iAssist Operations
    mount_path: /operations
    deployment_config: app/config/deployments/operations.yaml
  - id: security
    name: iAssist Security
    mount_path: /security
    deployment_config: app/config/deployments/security.yaml
```

## Operational Notes

- If deployment config file is missing, resolver falls back to built-in defaults.
- Unknown keys fail fast at startup with available-key hints.
- `all` is resolved using stable deployment order from the registry.
- Changing deployment config requires restarting the API service.

## Verify Effective Deployment

Run this in the project root:

```bash
python - <<'PY'
from app.deployment import resolve_deployment_plan
plan = resolve_deployment_plan("app/config/deployments/full.yaml")
for kind, keys in plan.selected_keys.items():
    print(kind, len(keys))
    for key in keys:
        print(f"  - {key}")
PY
```
