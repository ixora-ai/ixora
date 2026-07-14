# Registering a dash team in `app/registry.py`

## The correction

The dash template's `README.md` and the `employees/domain.py` docstring both instruct:

> Register in `_STANDALONE_AGENT_MODULES`.

**This is wrong.** AgentOS takes strict arguments:

```python
agents: Optional[List[Union[Agent, RemoteAgent]]] = None,
teams:  Optional[List[Union[Team, RemoteTeam]]]  = None,
```

A dash `bundle.team` is a `Team`, not an `Agent`. Putting it in `_STANDALONE_AGENT_MODULES` routes it into the `agents` list, where AgentOS will either reject it or duck-type incorrectly.

**Register in `TEAMS` instead.**

## Exact change

Edit `app/registry.py` and add a new entry to the `TEAMS` dict:

```python
TEAMS: dict[str, ComponentSpec] = {
    "ibmi-team": ComponentSpec( ... ),
    "multi-system-security": ComponentSpec( ... ),
    "ibmi-dash-<domain_id>": ComponentSpec(
        "ibmi-dash-<domain_id>",               # registry key == team_id
        "agents.dash.examples.<domain_id>.domain",  # module path
        "<domain_id>_team",                    # attribute name in the module
    ),
}
```

The registry key **must** match the team's `AGENT_ID` / `config.team_id` — which is `ibmi-dash-{domain_id}` by construction.

Then extend `LEGACY_DEFAULT_SELECTION["teams"]` for predictable ordering under `teams: all`:

```python
LEGACY_DEFAULT_SELECTION: dict[ComponentKind, list[str]] = {
    # ...
    "teams": ["ibmi-team", "multi-system-security", "ibmi-dash-<domain_id>"],
    # ...
}
```

## Why this matters

`app/deployment.py` loads components by kind:

```python
for kind in CONFIG_KINDS:  # "agents", "teams", "workflows", "knowledge"
    loaded[kind] = [_load_component(kind, key) for key in plan.selected_keys[kind]]
```

And those lists go directly into `AgentOS(agents=..., teams=..., ...)`. A `Team` in the `agents` list is a runtime misfit. Registering under `TEAMS` routes correctly.

## Deployment config interaction

`app/config/deployments/full.yaml` uses `teams: all`. `all` resolves to `KIND_ORDER["teams"]`, which is `LEGACY_DEFAULT_SELECTION["teams"]` + the sorted remainder. So:

- Adding to `TEAMS` alone makes the team visible under `teams: all` (sorted-remainder path).
- Adding to `LEGACY_DEFAULT_SELECTION["teams"]` gives explicit ordering.

Both edits are small; include both.

## Verifying the registration took effect

```bash
docker compose restart agentos-api
sleep 15
curl -s http://localhost:8000/teams | python -c \
    "import sys,json; [print(f'- {t[\"id\"]}: {t[\"name\"]}') for t in json.load(sys.stdin)]"
```

The new team's id/name should appear. Startup logs contain:

```
DEBUG *************** Team ID: ibmi-dash-<domain_id> ***************
DEBUG *********** Agent ID: <domain_id>-analytics-analyst ***********
DEBUG ********** Agent ID: <domain_id>-analytics-engineer ***********
```
