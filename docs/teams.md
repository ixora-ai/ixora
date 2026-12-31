# Teams

A team is a leader model plus member agents. The leader reads the request, delegates to one or more members, and combines their answers. A team manifest (`kind: Team`) defines a stored team whose members are agents applied from `ixora/v3` manifests, and it is applied like an agent manifest. The instance ships no team of its own apart from Ixora Assistant (`superagent`), the manager team that agno builds. The IBM i team is an example manifest, [`ibmi-examples/ibmi-agents/ibmi-team`](https://github.com/ixora-ai/ibmi-examples/tree/main/ibmi-agents/ibmi-team), which you apply after its four member agents ([The IBM i team](#the-ibm-i-team)).

## Team manifests

A team manifest is a Markdown file, `team.md`. Its YAML front matter names applied agents by id and sets a model preference and a mode, and its body is the leader's instructions. A `team.yaml` with the same keys and the instructions under `instructions` works too. [`cookbook/teams/shop-team`](https://github.com/ixora-ai/cookbook/tree/main/teams/shop-team) puts the two demo agents `postgres-sales` and `mysql-support` behind one leader:

```markdown
---
apiVersion: ixora/v3
kind: Team
id: shop-team
name: Shop Team
description: Answers questions that span the demo shop's sales database on Postgres and its support database on MySQL.
model: anthropic:claude-sonnet-4-6
mode: coordinate
members:
  - postgres-sales
  - mysql-support
---

You lead the shop team. Send questions about customers, products and orders to
the Sales Analyst, and questions about tickets to the Support Desk Analyst.
```

The schema is narrow on purpose and refuses any other key. The leader has no `sources`, `tools`, `prebuilt`, `toolkits`, `skills`, `knowledge`, `learning` or `options`, so it can only delegate: every database call a team run makes is a member's call, on the member's own sources and connections and under the member's own approval settings. The schema is [`docs/schemas/team-manifest.v3.schema.json`](schemas/team-manifest.v3.schema.json).

| Field | Meaning |
|---|---|
| `id`, `name`, `description` | As for an agent. The id must be free, or belong to a team that a team manifest defines. |
| `instructions` | Instructions added after the body, inline or `{file: path}`. In a `team.yaml`, all of the leader's instructions. A credential in them, or in the description, is refused. |
| `model` | The leader's preferred `provider:model-id`. It runs while the instance catalog holds it; otherwise the instance default runs, and the apply reports a warning. |
| `mode` | `coordinate` (the default) delegates and combines the answers, `route` hands the request to one member and returns its answer, and `broadcast` asks every member. |
| `members` | One to 32 ids, each listed once. Each must be an agent applied from an `ixora/v3` manifest that the applier may see: their own, an unowned one, or a published one. An applied manifest agent is always published, so a team may name another person's agent. A code-defined agent, a Studio-built agent and a team are refused. |

### Apply, diff and pins

`POST /teams:apply` and `POST /teams:diff` take `{manifest, files, source, expected_version}`, the agent bundle without its `secrets`, `pins`, `connections` and `confirm_lend`. `expected_version` is optional. A version number means the apply replaces that version and is refused with `409 version_conflict` when another one is current. `0` means the apply creates the team: it is refused with `409 version_conflict`, whose `current_version` is the team's current version, when the team already exists, before the owner check. A client that only means to create a team, such as `ixora teams create`, can send `0` so that it never changes a team someone else created first. Both need the same scopes as an agent's apply and diff (`components:write`, `components:read`), so a member may create a team. An apply also needs `agents:<id>:run` for every member, because the team's runs need it ([Runs](#runs)); a diff does not. The first apply makes the caller the team's owner, and afterwards only the owner or an admin may apply to it. The answer names the owner in `owner`. When an admin's apply or diff changes a team that someone else owns, `warnings` holds the sentence "Owned by <owner>, not you: this apply changes their team and the owner stays <owner>." The answer is:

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
  "owner": "alice",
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
| 409 `team_id_taken` | The id belongs to an agent (archived or not), a code-defined agent or team, or a live stored team no team manifest defines. The sentence says which. |
| 409 `team_archived` | The id belongs to an archived team, which you may restore. |
| 409 `version_conflict` | `expected_version` is not the current version, or it is `0` and the team exists. |

### Read-only, rollback and delete

A team that a team manifest defines is read-only through agno's routes: `PATCH /components/{id}`, `POST /components/{id}/configs`, `PATCH /components/{id}/configs/{version}` and `POST /components/{id}/configs/{version}/set-current` answer `409 definition_managed`, and Platform Builder refuses to edit it. There is no rollback route: applying the team's earlier file from git writes it again as a new version.

Delete is agno's archive, `DELETE /components/{id}`. The team leaves the listings, its id stays taken, and its members, their versions and their connections are untouched. agno refuses to archive an agent while a live team pins it, so delete the team first.

### The leader's model

A team manifest stores no model. Each time the team loads, ixora builds the leader's model before agno rehydrates the team: the manifest's preference while the catalog holds it, else the instance default, with the instance's stored provider key. A stored team made another way is held to the same rules. A team with no model runs the instance default, and a team whose model names a provider ixora builds gets the stored key too. When the leader's model cannot be built, the team does not load, because agno would otherwise give the leader its own default model on the environment's key, outside the catalog.

### Runs

A run or a continue of a team needs the team's own run scope and, for every stored agent the team runs (nested teams' members included), `agents:<id>:run`, so a role limited to named agents cannot run another agent through a team. A stored workflow is held to the same rule for the stored agents its steps run. A caller who lacks a member's scope gets `403 member_run_denied`, which names the team (or workflow) and the member in `agent`.

The run guard checks this when agno starts or continues the run, so every way of running a team passes the check: the REST run routes, a background run, a schedule, a Company Task, the `/mcp` run tools, A2A, and Ixora Assistant's `run_team`. The REST run routes also check it before the run starts, so a streamed or background run is refused with the 403 rather than with an error event or a failed run. The check reads the team version the run loads (a pinned `version`, or the version a continued run is stamped with). The scopes are the caller's: within a request, the scopes the sign-in check gave the request; in the run queue, those of the user or service account the run belongs to (for a schedule, its owner; for a Company Task, the user who accepted it), worked out again when the run starts. A run whose caller scopes cannot be found is refused. A Slack bot cannot answer for a stored team, but Ixora Assistant's bot can run one through `run_team`; that run is refused, because a Slack message runs as no Ixora user. A schedule with no owner cannot run a stored agent, team or workflow at all (`403 run_owner_required`). Inspecting, applying or loading a team is never checked this way; applying it needs the member scopes for its own reasons ([Apply, diff and pins](#apply-diff-and-pins)). Ixora Assistant (`superagent`) runs no stored agent itself, so running it needs no member scope. A team run takes no connection override (`400 override_not_supported`). Each member runs on its own sources: its tool calls use the member's connections, and each call's audit line names the caller (`__scheduler__` for a schedule's or a Company Task's run), the member (`agent=`) and the team (`team=`). A member tool that needs approval pauses the whole team run, and the paused run's requirement names the member (`member_agent_id`); continuing the team run with the requirement confirmed runs the tool on the member's connection. The leader has no tools, so it has nothing of its own to approve.

## The IBM i team

[`ibmi-examples/ibmi-agents/ibmi-team`](https://github.com/ixora-ai/ibmi-examples/tree/main/ibmi-agents/ibmi-team) is a team manifest whose leader routes IBM i requests to the four IBM i example agents and combines their answers:

```text
                  ibmi-team (leader, no tools)
       /              |                 |                  \
 ibmi-agent   ibmi-security-agent   ibmi-sysadmin-agent   ibmi-knowledge-agent
```

The leader sends security, authority and compliance questions to `ibmi-security-agent`; jobs, performance, PTFs and CVEs to `ibmi-sysadmin-agent`; documentation lookups to `ibmi-knowledge-agent`; and every other IBM i request, such as SQL, CL or schema exploration, to `ibmi-agent`. A request that spans domains goes to several members, and the leader combines their answers. The routing rules are in the example's `instructions.md`.

Apply the four agents first, each agent with an IBM i source with `--connection system=<name>`, and then the team. Run these commands from a clone of [ixora-ai/ibmi-examples](https://github.com/ixora-ai/ibmi-examples):

```bash
ixora agents apply ibmi-agents/ibmi-agent --connection system=acmedev
ixora agents apply ibmi-agents/ibmi-security-agent --connection system=acmedev
ixora agents apply ibmi-agents/ibmi-sysadmin-agent --connection system=acmedev
ixora agents apply ibmi-agents/ibmi-knowledge-agent
ixora teams apply ibmi-agents/ibmi-team
```

Like every team manifest, its leader has no tools, so every IBM i call in a run is a member's call, on that member's own `system` source and under that member's approval mode. The example's [README](https://github.com/ixora-ai/ibmi-examples/blob/main/ibmi-agents/README.md) says what each agent needs from the instance.

## Code-defined teams

The instance ships none. A pack can still declare one (`team(...)` in a pack under `app/packs/catalog/`; [`template.py`](../app/packs/catalog/template.py) shows the shape), and AgentOS then serves it from code. A code-defined team's id is taken, so no team manifest may use it, and `GET /teams/{id}/members` answers 404 `team_not_found` for it. `ixora teams set-model <team_id> <provider:model-id>` switches the leader model of a team that AgentOS serves from memory, and `--member <member_id>` one member's, until the instance restarts. Today that is only Ixora Assistant (`superagent`, member `platform-builder`). It needs `teams:write`, which only admins hold, and answers 409 `definition_managed` for a team a manifest defines, whose leader model comes from its manifest ([The leader's model](#the-leaders-model)): "Team <id> is defined by a manifest: set model: in its manifest and run ixora teams apply." An id that names no team answers 404. A code-defined agent with IBM i tools has no connection to run on, because only a manifest agent's sources name one, so a new IBM i capability is a manifest agent.
