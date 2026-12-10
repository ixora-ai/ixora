# Teams

A team is a leader model plus member agents. The leader reads the request, delegates to one or more members, and combines their answers. An instance has two kinds of team. A team manifest (`kind: Team`) defines a stored team whose members are agents applied from `ixora/v3` manifests, and it is applied like an agent manifest. The built-in `ibmi-team` is defined in code and ships in the `ibmi-core` pack.

## Team manifests

A team manifest names applied agents by id and gives the leader its instructions, a model preference and a mode. [`examples/toolbox/shop-team`](../examples/toolbox/shop-team) puts the two demo agents `postgres-sales` and `mysql-support` behind one leader:

```yaml
apiVersion: ixora/v3
kind: Team
id: shop-team
name: Shop Team
description: Answers questions that span the demo shop's sales database on Postgres and its support database on MySQL.
instructions: { file: instructions.md }
model: anthropic:claude-sonnet-4-6
mode: coordinate
members:
  - postgres-sales
  - mysql-support
```

The schema is narrow on purpose and refuses any other key. The leader has no `sources`, `tools`, `prebuilt`, `toolkits`, `skills`, `knowledge`, `learning` or `options`, so it can only delegate: every database call a team run makes is a member's call, on the member's own sources and connections and under the member's own approval settings. The editor schema is [`docs/schemas/team-manifest.v3.schema.json`](schemas/team-manifest.v3.schema.json).

| Field | Meaning |
|---|---|
| `id`, `name`, `description` | As for an agent. The id must be free, or belong to a team that a team manifest defines. |
| `instructions` | The leader's instructions, inline or `{file: path}`. A credential in them, or in the description, is refused. |
| `model` | The leader's preferred `provider:model-id`. It runs while the instance catalog holds it; otherwise the instance default runs, and the apply reports a warning. |
| `mode` | `coordinate` (the default) delegates and combines the answers, `route` hands the request to one member and returns its answer, and `broadcast` asks every member. |
| `members` | One to 32 ids, each listed once. Each must be an agent applied from an `ixora/v3` manifest that the applier may see: their own, an unowned one, or a published one. An applied manifest agent is always published, so a team may name another person's agent. A code-defined agent, a Studio-built agent and a team are refused. |

### Apply, diff and pins

`POST /teams:apply` and `POST /teams:diff` take `{manifest, files, source, expected_version}`, the agent bundle without its `secrets`, `pins`, `connections` and `confirm_lend`. `expected_version` is optional. A version number means the apply replaces that version and is refused with `409 version_conflict` when another one is current. `0` means the apply creates the team: it is refused with `409 version_conflict`, whose `current_version` is the team's current version, when the team already exists, before the owner check. A client that only means to create a team, such as `ixora teams create`, can send `0` so that it never changes a team someone else created first. Both need the same scopes as an agent's apply and diff (`components:write`, `components:read`), so a member may create a team. An apply also needs `agents:<id>:run` for every member, because the team's runs need it ([Runs](#runs)); a diff does not. The first apply makes the caller the team's owner, and afterwards only the owner or an admin may apply to it. The answer is:

```json
{
  "team_id": "shop-team",
  "action": "created",
  "version": 1,
  "previous_version": null,
  "source": {"ref": "main", "commit": "4a814ca", "dirty": false},
  "previous_source": null,
  "changes": [],
  "warnings": [],
  "members": [
    {"agent_id": "postgres-sales", "name": "Sales Analyst (Postgres)", "pinned_version": 2,
     "previous_pinned_version": null, "current_version": 2, "state": "current"}
  ]
}
```

Every version an apply writes pins each member at the member's current version, through agno's own link rows, which is what agno's component routes and Platform Builder do. The team runs the pinned member versions until it is applied again. A member that is applied again with new instructions is therefore not picked up by the team, and a member applied again with other sources or tools, of any kind (IBM i tools, Toolbox tools, toolkits or file systems), makes the team's runs answer `409 sources_changed`, because the member's connections and Toolbox process serve only its current version. Applying the same team file again fixes both, because the pins are not part of the digest:

| `action` | When |
|---|---|
| `created` | The id was free. |
| `updated` | The definition changed. `changes` lists the content changes (name, model, description, instructions) and the surface changes (mode, members added, removed or reordered). |
| `repinned` | The definition is the same and a member has a newer version: a new team version pins the members' current versions. |
| `unchanged` | The definition is the same and every pin is current. |

`GET /teams/{id}/members` (scope `teams:read`) lists the members of a stored team the caller may see, from any source: a team manifest, `ixora components create` or Platform Builder. It answers 404 `team_not_found` for a code-defined team. Each member has a state:

| State | Meaning |
|---|---|
| `current` | The team pins the member's current version. |
| `stale` | The team pins an older version, which still runs. |
| `blocked` | The pinned version declares other sources or tools than the current one, so the team's runs are refused with `409 sources_changed`. |
| `gone` | The member is archived. |
| `hidden` | The caller may not see the member under agno's catalog rule (another person's draft, for example), so the entry shows only its `agent_id` and pins; `name` and `current_version` are null. |

### Refusals

| Status and id | When |
|---|---|
| 422 `invalid_request` | The manifest or the bundle has a key the schema does not know, no members, a member listed twice, or another mode. |
| 400 `manifest_invalid` | A member is not an applied `ixora/v3` agent the applier may see, the instructions file is missing, or the text holds a credential. |
| 403 `not_agent_owner` | Someone other than the owner or an admin applies to the team. |
| 403 `member_run_denied` | The applier does not hold `agents:<id>:run` for a member. The sentence names the member. |
| 409 `team_id_reserved` | The id is one of the four agent ids the built-in IBM i team depends on (`ibmi-agent`, `ibmi-knowledge-agent`, `ibmi-security-agent`, `ibmi-sysadmin-agent`). No caller, an admin included, may give a team one of them. |
| 409 `team_id_taken` | The id belongs to an agent (archived or not), a code-defined agent or team, or a live stored team no team manifest defines. The sentence says which. |
| 409 `team_archived` | The id belongs to an archived team, which you may restore. |
| 409 `version_conflict` | `expected_version` is not the current version, or it is `0` and the team exists. |

### Read-only, rollback and delete

A team that a team manifest defines is read-only through agno's routes: `PATCH /components/{id}`, `POST /components/{id}/configs`, `PATCH /components/{id}/configs/{version}` and `POST /components/{id}/configs/{version}/set-current` answer `409 definition_managed`, and Platform Builder refuses to edit it. There is no rollback route: applying the team's earlier file from git writes it again as a new version.

Delete is agno's archive, `DELETE /components/{id}`. The team leaves the listings, its id stays taken, and its members, their versions and their connections are untouched. agno refuses to archive an agent while a live team pins it, so delete the team first.

### The leader's model

A team manifest stores no model. Each time the team loads, ixora builds the leader's model before agno rehydrates the team: the manifest's preference while the catalog holds it, else the instance default, with the instance's stored provider key. A stored team made another way is held to the same rules. A team with no model runs the instance default, and a team whose model names a provider ixora builds gets the stored key too. When the leader's model cannot be built, the team does not load, because agno would otherwise give the leader its own default model on the environment's key, outside the catalog.

### Runs

A run or a continue of a stored team through the REST run routes (`POST /teams/{id}/runs` and its continue) needs `teams:<id>:run` and, for every stored agent the team runs (nested teams' members included), `agents:<id>:run`, so a role limited to named agents cannot run another agent through a team over REST. The check is in the REST run guard only: a team run started over `/mcp`, A2A or by Ixora Assistant does not pass it, and stored workflows are not checked. A caller who lacks a member's scope gets `403 member_run_denied`, which names the team and the member. The check reads the team version the run loads (a pinned `version`, or the version a continued run is stamped with). A scheduled run is checked against the schedule owner's scopes, not the scheduler's; a schedule with no owner runs with the scheduler's `agents:run`. A Slack bot cannot answer for a stored team, so no Slack run reaches the check. The built-in `ibmi-team` and Ixora Assistant (`superagent`) are not checked per member. A team run takes no connection override (`400 override_not_supported`). Each member runs on its own sources: its tool calls use the member's connections, and the audit line names the caller. A member tool that needs approval pauses the whole team run, and the paused run's requirement names the member (`member_agent_id`); continuing the team run with the requirement confirmed runs the tool on the member's connection. The leader has no tools, so it has nothing of its own to approve.

## Inventory

<!-- When adding a code-defined team, add a row here and a section below. -->

The code-defined teams:

| Team ID | Name | Object | Members | Pack |
|---|---|---|---|---|
| `ibmi-team` | IBM i Team | `teams.ibmi_team:ibmi_team` | IBM i Agent, Security, Sys Admin, Knowledge | `ibmi-core` |

With `IXORA_SYSTEM_ID` set, the id gets the suffix `--<id>` (for example `ibmi-team--prod`), as agent ids do.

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

Every IBM i tool call in a team run, the leader's and each member's, runs on source `system` of the applied `ibmi-agent` manifest agent ([`examples/ibmi-agents/ibmi-agent`](../examples/ibmi-agents/ibmi-agent)), whoever makes the call. Until `ibmi-agent` is applied, a run of the team is refused with `409 connection_required`.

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

## Add a code-defined team

A new team is usually a team manifest (above). A code-defined team is for a built-in one:

1. Create `teams/<name>.py` with `TEAM_ID`, `NAME`, `DESCRIPTION`, and a `Team` whose members are team-member copies of existing agents.
2. Add a `team(...)` entry to a pack in `app/packs/catalog/`, copying the `ibmi-team` entry.
3. Run `make manifest`.
4. Add a row to the inventory above and to the artifact index in [deployment.md](deployment.md).
5. Restart the API (`docker compose restart agentos-api`) and verify with `ixora teams list` and `ixora teams run <team_id> '<message>'`.
