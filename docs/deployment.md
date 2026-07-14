# Deployment Configuration

This document is the deployment reference for Ixora. It indexes all deployable artifacts and explains how to control what is loaded into AgentOS.

## Files and Runtime Inputs

| Artifact | Path | Purpose |
|---|---|---|
| Component registry | `app/packs/` | Single source of truth: components declared as packs (catalog in `app/packs/catalog/`) |
| Deployment loader | `app/packs` | `load_deployment()` — reads the `packs:` selection, resolves dependencies, and builds components |
| Deployment config | `app/config/deployments/full.yaml` | Admin-controlled selection of agents, teams, workflows, and knowledge |
| AgentOS bootstrap | `app/main.py` | Loads resolved deployment selection and registers with AgentOS |
| AgentOS factory | `app/factory.py` | `create_agent_os()` — builds AgentOS instance from deployment config |
| Multi-instance bootstrap | `app/multi_main.py` | Mounts multiple AgentOS apps in one FastAPI parent app |
| Multi-instance config | `app/config/instances.yaml` | Defines mounted instances and per-instance deployment config paths |
| Config override env var | `IAASSIST_DEPLOYMENT_CONFIG` | Optional path to an alternate deployment YAML |
| Multi-config override env var | `IAASSIST_INSTANCES_CONFIG` | Optional path to an alternate instances YAML |

## How Selection Works

1. `app/main.py` calls `create_agent_os()` from `app/factory.py`.
2. Factory calls `load_deployment(...)` from `app/packs`.
3. Resolver reads `app/config/deployments/full.yaml` (or the path in `IAASSIST_DEPLOYMENT_CONFIG`).
4. Selected pack ids are validated against the pack catalog in `app/packs/`.
5. Each selected pack's dependency closure is pulled in automatically.
6. Resolved objects are loaded via `importlib` and registered into AgentOS.

## Single Source of Truth for Agent IDs

Each agent module declares a plain module-level `AGENT_ID` string — it names the agent and selects its instruction file. A pack entry in `app/packs/catalog/` binds that agent to a deployment key by declaring it (with a matching id) in the pack; team, workflow, and knowledge keys are declared the same way. Copy the shape of an existing entry (`app/packs/catalog/ibmi_core.py`) when adding one.

Keep an agent's `AGENT_ID` and its pack entry id in sync.

## Deployment YAML Schema

`app/config/deployments/full.yaml` selects by pack under a single top-level key:

- `packs`: a list of pack ids, or `all`

`all` (or an absent `packs` key) selects every pack in the catalog. Each selected pack's `depends_on` is pulled in automatically.

Current default:

```yaml
packs: all
```

## Artifact Index

<!-- When adding components, update the tables below and the pack catalog in app/packs/catalog/ (copy an existing entry) -->

### Agents

| Key | Module | Object | Dependencies |
|---|---|---|---|
| `ibmi-agent` | `agents.ibmi_agent` | `ibmi_assistant` | `knowledge:ibmi-knowledge`, `knowledge:security-knowledge` |
| `ibmi-security-agent` | `agents.ibmi_security_agent` | `security_assistant` | `knowledge:ibmi-knowledge`, `knowledge:security-knowledge` |
| `ibmi-sysadmin-agent` | `agents.ibmi_sysadmin_agent` | `sysadmin_agent` | `knowledge:ibmi-knowledge`, `knowledge:security-knowledge` |
| `ibmi-knowledge-agent` | `agents.ibmi_knowledge_agent` | `knowledge_agent` | — |
| `ibmi-agent-builder` | `agents.ibmi_studio_agent` | `ibmi_studio_agent` | — (env-gated by `IXORA_ENABLE_BUILDER`) |

### Teams

| Key | Module | Object | Dependencies |
|---|---|---|---|
| `ibmi-team` | `teams.ibmi_team` | `ibmi_team` | `agents:ibmi-agent`, `agents:ibmi-security-agent`, `agents:ibmi-sysadmin-agent`, `agents:ibmi-knowledge-agent`, `knowledge:ibmi-knowledge`, `knowledge:security-knowledge` |
| `multi-system-security` | `teams.multi_system_security` | `multi_system_security_team` | `agents:ibmi-security-agent`, `knowledge:security-knowledge` |

### Workflows

| Key | Module | Object |
|---|---|---|
| `security-assessment-v2` | `workflows.security_assessment` | `security_assessment` |

### Knowledge

| Key | Module | Object |
|---|---|---|
| `ibmi-knowledge` | `learning` | `ibmi_knowledge` |
| `security-knowledge` | `knowledge.security.knowledge_base` | `security_knowledge` |
| `user-knowledge` | `knowledge.user.knowledge_base` | `user_knowledge` |

## Configuration Examples

### Deploy everything (the default)

```yaml
packs: all
```

### Deploy specific packs

```yaml
packs:
  - ibmi-core
```

Each selected pack pulls in the packs it declares in `depends_on` automatically. Pack ids come from the catalog in `app/packs/catalog/`.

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
from app.packs import load_deployment
deployment = load_deployment("app/config/deployments/full.yaml")
print("packs:", ", ".join(deployment.selected_packs))
for kind, keys in deployment.selected_keys.items():
    print(kind, len(keys))
    for key in keys:
        print(f"  - {key}")
PY
```
