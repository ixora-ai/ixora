# Teams

A team is a leader model plus member agents. Ixora's teams use agno's `TeamMode.coordinate`: the leader reads the request, delegates to one or more members, and combines their answers.

## Inventory

<!-- When adding a team, add a row here and a section below. -->

| Team ID | Name | Object | Members | Pack |
|---|---|---|---|---|
| `ibmi-team` | IBM i Team | `teams.ibmi_team:ibmi_team` | IBM i Agent, Security, Sys Admin, Knowledge | `ibmi-core` |

With `IXORA_SYSTEM_ID` set, the id gets the suffix `--<id>` (for example `ibmi-team--default`), as agent ids do.

## IBM i Team

```text
                 IBM i Team (leader)
       /           |            |            \
 IBM i Agent   Security     Sys Admin     Knowledge
               Agent        Agent         Agent
```

| Setting | Value |
|---|---|
| File | `teams/ibmi_team.py` |
| Mode | `TeamMode.coordinate` |
| Leader model | `get_model(agent_id=TEAM_ID, leader=True)`: `agents.ibmi-team.leader_model` in `agent_models.yaml`, else `IXORA_LEADER_MODEL` or `defaults.leader_model`, else the default model |
| Member model | The member's own `team_model` in `agent_models.yaml`, else `IXORA_TEAM_MODEL` or `defaults.team_model`, else the default model |
| Leader tools | An unscoped `IBMiToolkit`, plus Slack tools when `SLACK_TOKEN` is set |
| Storage | Postgres (`agent_db`) |
| Learning | The shared learning machine, `get_learning()` |
| `show_members_responses` | `True` |

`ixora teams set-model <team_id> <provider:model-id>` switches the leader's model, and `--member <member_id>` one member's. The change lasts until the instance restarts. It needs `teams:write`, which only admins hold.

### Routing

The leader's instructions in `teams/ibmi_team.py` route by domain:

- Security posture, authorities, compliance, attack vectors → Security Agent
- Jobs, job logs, performance, PTFs, CVE assessment → Sys Admin Agent
- Documentation lookups with no SQL, and questions about uploaded documents → Knowledge Agent
- Other IBM i work (SQL, CL, schema exploration) → IBM i Agent
- Cross-domain requests → several members, one combined answer

The leader has IBM i tools of its own but uses them only for trivial single-step lookups. Its instructions also include `GUARDRAILS` and `SQL_POLICY`.

### IBM i connections in a team run

Every IBM i tool call runs on a connection chosen for whoever makes the call. The leader and each member have their own `default` profile slot:

- **Leader:** the slot of the team id (`ibmi-team`).
- **Member:** the slot of the id agno derives from the member's name, for example `ibm-i-sys-admin-agent`. List them with `ixora teams get <team_id> --json members`. Binding `ibmi-sysadmin-agent` does not bind the team's copy.

Each slot runs on its binding (`ixora agents bind <id> <connection>`, admin only for code-defined teams and agents), else on the caller's default connection. A scheduled team run uses bindings only: the schedule is refused with `409 bindings_required` until every slot is bound, and the error carries the `ixora agents bind` commands to run.

To work with several IBM i systems from one instance, store a connection for each system (`ixora connections add`) and bind each agent or member to the one it should use.

## Team members are deep copies

Each agent module builds its team-member variant from the main agent (see [agents.md](agents.md#how-an-agent-module-is-built)):

```python
sysadmin_team_member = sysadmin_agent.deep_copy(
    update={
        "model": team_model,  # the team-member model
        "role": DESCRIPTION,  # what the leader routes on
        "id": None,           # not registered as a separate agent
    }
)
```

The copy keeps the main agent's tools, instructions, skills, and knowledge. Confirmation gates live in the IBM i toolkit, so members pause for the same tool calls as the main agents.

## Add a team

1. Create `teams/<name>.py` with `TEAM_ID`, `NAME`, `DESCRIPTION`, and a `Team` whose members are team-member copies of existing agents.
2. Add a `team(...)` entry to a pack in `app/packs/catalog/`, copying the `ibmi-team` entry.
3. Run `make manifest`.
4. Add a row to the inventory above and to the artifact index in [deployment.md](deployment.md).
5. Restart the API (`docker compose restart agentos-api`) and verify with `ixora teams list` and `ixora teams run <team_id> '<message>'`.
