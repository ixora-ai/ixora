# Instances System

This document explains the multi-instance AgentOS system implemented in iAssist.

## Overview

The instances system lets you run multiple logical AgentOS applications under one FastAPI server process.

- One server port
- Multiple mounted AgentOS apps (path-based)
- Per-instance deployment config for agents/teams/workflows/knowledge
- Shared underlying storage by default

Runtime entrypoint: `app/multi_main.py`
Configuration: `app/config/instances.yaml`

## Request Routing Model

Each instance is mounted at a unique `mount_path`.

Currently one instance is configured:

- `/full` -> Full instance (all agents, teams, workflows)

The parent app also exposes:

- `GET /healthz` -> parent health endpoint
- `GET /instances` -> effective instance list and resolved component selections
- `GET /` -> optional redirect to `default_instance` mount path

## Configuration File

`app/config/instances.yaml` schema:

- `default_instance` (optional): instance `id` used for root redirect
- `redirect_root_to_default` (optional, default `true`)
- `instances` (required): list of instance definitions

Each instance entry:

- `id` (required): unique identifier
- `name` (required): display name passed to AgentOS
- `mount_path` (required): unique route prefix; must not be `/`
- `deployment_config` (required): path to deployment YAML (`app/config/deployments/full.yaml` format)
- `app_config` (optional, default `app/config/app.yaml`)
- `tracing` (optional, default `true`)
- `enable_mcp_server` (optional, default `true`)

Validation enforced by `app/instances.py`:

- duplicate `id` rejected
- duplicate `mount_path` rejected
- invalid `default_instance` rejected
- missing/empty required fields rejected

## Current Instances

Configured in `app/config/instances.yaml`:

1. `full` -> `app/config/deployments/full.yaml`

Additional instances can be added by creating a deployment YAML in `app/config/deployments/` and adding an entry to `instances.yaml`.

This keeps a stable 5-bucket model that can evolve by changing deployment YAMLs without changing runtime code.

## Startup

Local:

```bash
uvicorn app.multi_main:app --host 0.0.0.0 --port 8100 --reload
```

Docker Compose (profile `multi`):

```bash
docker compose --profile multi up -d --build agentos-api-multi
```

## Storage Behavior

Current behavior is shared storage across instances.

What is shared:

- Postgres backend (`DB_*` env vars)
- pgvector knowledge stores
- Agent/knowledge content tables
- Any common DB-backed memory/session data
- Pal file storage path in shared volume unless explicitly isolated by configuration

Implication:

- Instances are logical API buckets, not data-isolated tenants.
- Same artifact included in multiple instances can access shared memory/learning data.

## How It Composes With Deployment System

Each instance points to a deployment YAML that is resolved by the pack loader in `app/packs` (invoked from `app/factory.py` at startup):

- dependency expansion (each pack's `depends_on` is pulled in automatically)
- key validation
- object loading

So the instances system controls **which AgentOS apps exist**, and each deployment config controls **what each app contains**.

## Operational Checklist

When adding a new instance:

1. Create a deployment file in `app/config/deployments/<name>.yaml`.
2. Add the instance entry in `app/config/instances.yaml`.
3. Ensure `mount_path` and `id` are unique.
4. Restart the API process.
5. Verify with `GET /instances`.

When modifying an instance:

1. Edit only its deployment YAML.
2. Restart API process.
3. Verify resolved selections in `GET /instances`.

## Troubleshooting

- Startup fails with config error:
  - Check `app/config/instances.yaml` required fields and duplicates.
- Instance missing expected tools/teams:
  - Check its referenced deployment YAML and dependency settings.
- Root route does not redirect:
  - Confirm `redirect_root_to_default: true` and valid `default_instance`.
