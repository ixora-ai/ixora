# Register a dash team in `app/registry.py`

A dash `bundle.team` is a `Team`. AgentOS takes agents and teams as separate lists (`agents: List[Agent | RemoteAgent]`, `teams: List[Team | RemoteTeam]`), so the team goes in `TEAMS`. `_STANDALONE_AGENT_MODULES`, which the template's README and the employees docstring suggest, feeds the agents list.

## The entry

Add the domain to `TEAMS`:

```python
TEAMS: dict[str, ComponentSpec] = {
    # ...existing entries...
    "ibmi-dash-<domain_id>": ComponentSpec(
        "ibmi-dash-<domain_id>",                    # registry key == team id
        "agents.dash.examples.<domain_id>.domain",  # module path
        "<domain_id>_team",                         # attribute in the module
    ),
}
```

The key must equal the team's id, `config.team_id`, which is `ibmi-dash-<domain_id>` by construction. The `ibmi-dash-` prefix also does the rest of the wiring: the registry derives a `KNOWLEDGE` entry `ibmi-dash-<domain_id>-knowledge` from the module's `bundle.knowledge`, and autoseed walks `TEAMS` for modules that expose `bundle`. Do not add a separate knowledge entry.

Then add the key to `LEGACY_DEFAULT_SELECTION["teams"]` so its position under `teams: all` is explicit:

```python
LEGACY_DEFAULT_SELECTION: dict[ComponentKind, list[str]] = {
    # ...
    "teams": ["ibmi-team", "multi-system-security", "ibmi-dash-<domain_id>"],
    # ...
}
```

## How the deployment picks it up

`app/deployment.py` loads each kind's selected keys and passes the lists straight to `AgentOS(agents=..., teams=..., ...)`. `app/config/deployments/full.yaml` selects `teams: all`, which resolves to `LEGACY_DEFAULT_SELECTION["teams"]` followed by the remaining `TEAMS` keys in sorted order. An entry in `TEAMS` alone is therefore served; the `LEGACY_DEFAULT_SELECTION` entry fixes its order.

After a restart, the team is served as `ibmi-dash-<domain_id>`, with members `ibmi-dash-<domain_id>-analyst` and `ibmi-dash-<domain_id>-engineer`. In multi-system mode each id gains a `--<SYSTEM_ID>` suffix.
