# Deployment configuration

How the API decides which agents, teams, workflows and knowledge bases to load, and the index of every deployable component.

## Files

| File | Purpose |
|---|---|
| `app/packs/__init__.py` | Pack model and loader: `read_selection()`, `resolve_selection()`, `load_deployment()` |
| `app/packs/catalog/` | The packs. `ALL_PACKS` in `__init__.py` is the roster; `template.py` is a worked example, not in the roster |
| `app/config/deployments/full.yaml` | Default selection: `packs: all` |
| `app/config/deployments/manifest.json` | Generated listing of the pack catalog. Regenerate with `make manifest`; CI checks it is current. The ixora CLI does not read it |
| `app/factory.py` | `create_agent_os()`: loads the selection and builds the AgentOS app |
| `app/company.py` | Company OS and Ixora Assistant (the team `superagent`) for `app.main` |
| `app/main.py` | Single-app entry point |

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
    - core
  ```

## Company OS and Ixora Assistant

`app.main` serves agno 3.3's Company OS and Ixora Assistant when `IXORA_COMPANY` is on (the default). `app/company.py` builds both:

- **Company** (`/company/*`): Goals, Sources, Routines, Projects, Tasks, the wiki and the decision log. The instance declares no Goals; they are created at runtime, through Ixora Assistant or the `ixora company` commands. Company's name is `IXORA_SYSTEM_NAME`, else `Ixora`, applied on first boot only.
- **Owners** (`app/company_access.py`): a Company record changes only by the person who created it or an admin; every caller with the read scope reads every record. The member role creates Goals, Projects, Tasks and Routines. A member's Routine or Task run, like a plain schedule, runs on the connections the agent's sources name, whoever owns them: the same connections the member reaches by running the agent directly. The boot stops when the owner checks cannot be attached to agno's write paths ([auth/README.md](../auth/README.md#company-os-and-ixora-assistant)).
- **Company tools on manifest agents** (`app/company_tools.py`): every manifest agent reads Goals, Projects and Tasks and proposes a Project or a Task. A manifest agent can leave them off with `company: false` ([agents.md](agents.md#company-tools)).
- **Mini Agent** (`miniagent`): the default Routine and Task executor. It is served for Company only: `GET /agents` and `GET /agents:runtime` leave it out, and a direct run is refused.
- **Ixora Assistant** (team `superagent`, member `platform-builder`): agno's OS Manager (called Super Agent in agno's docs), named in `app/company.py` (`MANAGER_NAME`). Listed in `GET /teams` after the code teams. It has no agno documentation server (`access_docs=False`), so the API makes no call to docs.agno.com. It keeps a notebook for each person (`assistant_notes` in `app/company.py`): a run reads and writes only the notebook of the person it runs for, a member browses only their own on `/filesystem` (namespace `assistant/notes`). An admin's file listing and search there show every person's notes, and reading one person's note needs `GET /filesystem/content` with that person's `user_id`.
- **Since agno 3.3** (upgrade steps: [release-notes/agno-3.3.md](release-notes/agno-3.3.md)):
  - A new Routine accepts none of its own Tasks. Automatic acceptance is on only when the request sets it (`auto_accept` on `POST /company/routines` or `POST /company/setup`, or Ixora Assistant's tool); agno's own default is on (`app/company_access.py`).
  - Ixora Assistant reports finished work: when a Task run or a background run it started ends, AgentOS starts a run of Ixora Assistant in the person's conversation that reports the result. A report is sent only when Ixora Assistant's model is one of the classes agno lists in `agno.os.manager.linked_work._DELIVERED_TO`: Claude (Anthropic, AWS, Azure, Vertex AI), Gemini, OpenAI (`OpenAIChat`, `OpenAIResponses`), Azure OpenAI and xAI, the last three only on the provider's own endpoint; any other provider, such as an OpenAI-compatible endpoint (`OpenAILike`), gets no report. When Ixora Assistant is reached through a Slack bot, the bot posts the outcome of a background run it started from a thread in that thread, for any model provider, and only while the person who asked may still run the agent or team ([interfaces.md](interfaces.md#ixora-assistant-results-in-the-thread)). The tool-call limits are agno's (96 per run).
  - Ixora Assistant starts runs in the background (`start_background_run`). Such a run uses the connections of the agent's sources, as a direct run does, and takes no per-run connection override ([agent-runtime](agent-runtime/README.md)).
  - A Project or a Task needs no Goal. agno keeps one Default Project, with no owner, for a Task that names no Project.
  - A Task carries context entries (`POST /company/tasks/{id}/context`, `DELETE /company/tasks/{id}/context/{entry_id}`). Only the Task's owner or an admin attaches or removes one.
  - Ixora Assistant pauses, resumes and deletes schedules from the chat (`pause_schedule`, `resume_schedule`, `delete_schedule`), under the caller's scopes and the owner checks. A person pauses, resumes and deletes their own schedules, and pauses and resumes their own Routines. Deleting a Routine needs an admin, as `DELETE /company/routines/{id}` does. An admin changes any schedule. A delete asks for confirmation. Each change is in the decision log, as the same REST call would be: the person as the actor, and the route the call stands for as the target, marked `[Ixora Assistant]` (for example `POST /company/routines/<id>/pause [Ixora Assistant]`). A refusal is recorded too: an owner refusal (`not_owner`), a missing scope, and a Company schedule only an admin changes (`admin_only`). The same holds for turning a Routine's auto-accept on or off from the chat (`PATCH /company/routines/<id>`).
  - An admin can pause, resume and delete any schedule on the plain `/schedules` routes, a member's Routine included, and pause and resume Company automation.
  - Ixora Assistant, Platform Builder and Mini Agent need their own scopes (`teams:superagent:run`, `agents:miniagent:run`, ...). The `member` role holds them; a custom role gets them from an admin ([auth/README.md](../auth/README.md)).
- **On agno 3.3.3** ([release-notes/agno-3.3.3.md](release-notes/agno-3.3.3.md)):
  - The scheduler sends its requests as the service account `scheduler-worker`, which holds the locked role `scheduler`. No route mints, re-roles, rotates or revokes the account, and nobody else is given the role.
  - A Source is edited in place (`PATCH /company/sources/{id}`) under the rules for adding one. Only an admin adds, edits or restores a GitHub or Slack Source.
  - `GET /company/attention/items` and `/counts` need `tasks:read`.
  - No Routine is bound to a service account (`422 routine_service_account`).
  - A Routine can use the built-in skills `scan-sources` and `propose-task`. Archiving a Goal archives its Routines, whoever owns them, and restoring it brings them back, a scheduled Routine paused. A Task moved back to Backlog keeps its executor.
  - Ixora Assistant runs a Routine from the chat (`run_routine`) only for its owner or an admin, as `POST /company/routines/{id}/trigger` does. Each run is in the decision log as `POST /company/routines/<id>/trigger [Ixora Assistant]`, with the person as the actor; a refusal for another person's Routine (`not_owner`) or a missing scope is recorded too.
- **On agno 3.3.4**: a Routine can also use the built-in skill `report-finding`, and its runs then report Findings (`/company/findings`). Creating or changing such a Routine needs `findings:write`, which the `member` role does not hold.
- **On agno 3.3.5** ([release-notes/agno-3.3.5.md](release-notes/agno-3.3.5.md)): an MCP client starts agents and teams with `run_agent` and `run_team`, which take `background`, and reads a longer run with `get_run`. The four async tools are gone. The boot adds one index to the Findings table.
- **On agno 3.3.6** ([release-notes/agno-3.3.6.md](release-notes/agno-3.3.6.md)): a Task whose run waits for an approval continues once the approval is decided. Over MCP, a team's run asks the client for approvals and can run as an MCP Task, as an agent's does. The boot adds columns to agno's service-accounts table and creates a table for named tokens, which Ixora does not use.
- **Approvals in the chat** (`app/assistant_approvals.py`): Ixora Assistant starts an agent or team with `run_agent` or `run_team` as a separate run. When that run pauses for a tool confirmation (for example `validate_and_run_sql`), Ixora Assistant calls `continue_paused_run`, which itself requires confirmation. Its own run pauses, and the client shows its usual approval prompt with the paused run's pending calls (tool name and arguments) in the call's arguments. On approval the tool continues the paused run with those calls confirmed and returns its result, so Ixora Assistant answers in the same chat; a run that pauses again needs another approval. On a rejection the server rejects the paused run's pending calls, with the person's note, before Ixora Assistant's run resumes; the model takes no part in it. The paused run continues without those calls, and none of them runs. The model then reads a JSON object with `"rejected": true`, the person's note in `note`, the paused run's ids, and `outcome` last, which says what ran. The paused run's `status` and `requirements` are included only when it paused again; an `error` replaces them when the run could not be rejected (it is not in this chat, it is no longer paused, or it waits for something other than a confirmation), and `outcome` then does not say whether its calls ran. This holds for a streamed, a non-streamed and a queued continue. Two approvals or rejections that arrive together continue the paused run once: the tool claims it first, and the other gets an `error` ([architecture.md → Continuing a paused run](architecture.md#continuing-a-paused-run)). The paused run's model reads each rejected call's result as a JSON object with `"rejected": true`, the note and an `outcome`, so a note that reads like a result is not taken as one. The `confirmation_note` of each requirement, in the paused run's record and in Ixora Assistant's, keeps the person's note as they wrote it; the `confirmation_note` of the tool calls holds the JSON object the model read. Calls that wait for user input, external execution or an admin's approval do not pass through the chat: the person who started the run continues it through its own continue route, after an admin approves it where one must. A paused workflow run is refused: it waits on step requirements, answered through `POST /workflows/{workflow_id}/runs/{run_id}/continue`. A run started in the background (`start_background_run`) that pauses for a confirmation is approved in the chat the same way. `check_background_run` shows what it waits for, and `continue_paused_run` takes the approval or rejection. The durable queue ran the run, so the tool hands the answer to the run's queue ticket, as the continue route does with `background=true`, and returns `status` `PENDING`. agno's worker continues the run with the person's authority, and `check_background_run` shows how it ends. A background run that waits for anything else is continued through its continue route with `background=true`, which `ixora agents continue` and `ixora teams continue` send on their own for a queued run.

Requirements, all on by default:

| Needs | Switch | Without it |
|---|---|---|
| Routines fire, `POST /company/routines/{id}/trigger`, automatic acceptance | `IXORA_SCHEDULER` | Routines never fire; trigger answers `503` |
| Tasks run | `IXORA_DURABLE_QUEUE` | Starting a Task answers `503` |

The boot logs a warning when Company is on and either switch is off.

The Routine template `summary` delivers only when the instance has a Slack bot (`ixora interfaces add slack`) and the Goal's `metadata.summary` names `slack` as its `interface` and a `destination`, for example `{"summary": {"interface": "slack", "destination": "#ops"}}`. agno then posts the summary through the first Slack bot the instance mounted. Otherwise a Routine made from it fails after its model calls, with `Goal summary requires an interface and destination` when the Goal names no interface or destination, or `Summary interface is not configured on AgentOS` when the instance has no Slack bot. Ixora configures no Telegram or WhatsApp interface.

Ixora Assistant, Platform Builder, Mini Agent and Company run on the platform default model and follow a change of it ([config.md](config.md#default-model)).

Access is in [auth/README.md](../auth/README.md#company-os-and-ixora-assistant).

## Component IDs

- An agent module declares a plain module-level `AGENT_ID` string. It names the agent and selects its instruction file `agents/instructions/<AGENT_ID>.md`.
- The pack entry declares the same ID and points at the object as `"module:attr"`.
- Keep the two in sync. Copy the `agent(...)` entry in `app/packs/catalog/template.py` when you add one.
- When `IXORA_SYSTEM_ID` is set, a code-defined component's runtime ID gets the suffix `--<system-id>` (see [config.md](config.md#multi-system-identity)).

## Artifact index

<!-- When you add a component, update these tables and its pack in app/packs/catalog/. -->

The `core` pack declares the three knowledge bases and no agent, team or workflow that the instance serves.

### Agents

None. The four IBM i agents are example manifests in [`ibmi-examples/ibmi-agents`](https://github.com/ixora-ai/ibmi-examples/tree/main/ibmi-agents) ([agents.md](agents.md#ibm-i-example-agents)).

### Teams

None. The IBM i team is the example team manifest [`ibmi-examples/ibmi-agents/ibmi-team`](https://github.com/ixora-ai/ibmi-examples/tree/main/ibmi-agents/ibmi-team) ([teams.md](teams.md#the-ibm-i-team)).

### Workflows

None.

### Built-in (agno)

Served with `IXORA_COMPANY` on, by `app/company.py`. Not in a pack.

| ID | Kind |
|---|---|
| `superagent` | team: Ixora Assistant |
| `platform-builder` | Ixora Assistant's member |
| `miniagent` | agent: Routine and Task executor, never listed |

### Knowledge

| ID | Object |
|---|---|
| `learned-knowledge` | `learning:learned_knowledge` |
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
