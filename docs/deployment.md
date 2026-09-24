# Deployment configuration

How the API decides which agents, teams, workflows and knowledge bases to load, and the index of every deployable component.

## Files

| File | Purpose |
|---|---|
| `app/packs/__init__.py` | Pack model and loader: `read_selection()`, `resolve_selection()`, `load_deployment()` |
| `app/packs/catalog/` | The packs. `ALL_PACKS` in `__init__.py` is the roster; `template.py` is a worked example, not in the roster |
| `app/config/deployments/full.yaml` | Default selection: `packs: all` |
| `app/config/deployments/manifest.json` | Pack manifest the ixora CLI reads for its pack picker. Regenerate with `make manifest` |
| `app/factory.py` | `create_agent_os()`: loads the selection and builds the AgentOS app |
| `app/main.py` | Single-app entry point |
| `app/multi_main.py` | Several apps under one server. See [instances.md](instances.md) |

Override the selection file with `IAASSIST_DEPLOYMENT_CONFIG`.

## How selection works

1. `app/main.py` calls `create_agent_os()`.
2. The factory calls `load_deployment()` with the selection file.
3. The loader reads the `packs:` key and validates each pack ID against the catalog. An unknown ID stops the boot and lists the available IDs.
4. A pack or component with `gated_by` is kept only when that feature flag (a field of `config/features.py`) is true.
5. Each selected pack's `depends_on` packs are added.
6. Each component's `needs` must name a component in the selection, or the boot stops.
7. Components are imported and registered with AgentOS.

Changing the selection needs an API restart.

## Selection file

One top-level key, `packs`:

```yaml
packs: all
```

- `all`, a missing `packs` key, or a missing file selects every pack in `ALL_PACKS`.
- A list selects those packs, in order:

  ```yaml
  packs:
    - ibmi-core
  ```

A stack installed by the ixora CLI keeps a per-instance selection in `~/.ixora/profiles/<id>.yaml` (`ixora stack packs`). The CLI mounts it at `app/config/deployments/_user/<id>.yaml` and sets `IAASSIST_DEPLOYMENT_CONFIG` to it.

## Component IDs

- An agent module declares a plain module-level `AGENT_ID` string. It names the agent and selects its instruction file `agents/instructions/<AGENT_ID>.md`.
- The pack entry declares the same ID and points at the object as `"module:attr"`.
- Keep the two in sync. Copy an entry in `app/packs/catalog/ibmi_core.py` when you add one.
- When `IXORA_SYSTEM_ID` is set, a built-in agent's runtime ID gets the suffix `--<system-id>` (see [config.md](config.md#multi-system-identity)).

## Artifact index

<!-- When you add a component, update these tables and its pack in app/packs/catalog/. -->

All built-in components are in the `ibmi-core` pack.

### Agents

| ID | Object |
|---|---|
| `ibmi-agent` | `agents.ibmi_agent:ibmi_assistant` |
| `ibmi-security-agent` | `agents.ibmi_security_agent:security_assistant` |
| `ibmi-sysadmin-agent` | `agents.ibmi_sysadmin_agent:sysadmin_agent` |
| `ibmi-knowledge-agent` | `agents.ibmi_knowledge_agent:knowledge_agent` |

### Teams

| ID | Object |
|---|---|
| `ibmi-team` | `teams.ibmi_team:ibmi_team` |

### Workflows

None deployed. `security-assessment-v2` (`workflows.security_assessment:security_assessment`) is commented out in `ibmi_core.py`; uncomment its entry to deploy it.

### Knowledge

| ID | Object |
|---|---|
| `ibmi-knowledge` | `learning:ibmi_knowledge` |
| `security-knowledge` | `knowledge.security.knowledge_base:security_knowledge` |
| `user-knowledge` | `knowledge.user.knowledge_base:user_knowledge` |

## Check the effective selection

This resolves IDs without importing or building any component:

```bash
uv run python - <<'PY'
from app.packs import read_selection, resolve_selection
ids, _ = read_selection("app/config/deployments/full.yaml")
plan = resolve_selection(ids)
print("packs:", ", ".join(plan.selected_packs))
for kind, keys in plan.selected_keys.items():
    print(f"{kind}: {', '.join(keys) or '-'}")
PY
```

Under `app.multi_main`, `GET /instances` returns each instance's resolved packs and components.
