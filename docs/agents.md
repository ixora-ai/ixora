# Agents

An agent on an Ixora instance is an `ixora/v3` manifest that a user applies with `ixora agents apply`; the instance stores it as a versioned component ([agent-builder.md](agent-builder.md)). A new instance has one agent ready to use, Ixora Assistant, and no database agent until someone applies one.

This page covers Ixora Assistant and the other components agno serves, the four IBM i example agents and the IBM i team example, the code-defined agents in the tree, the approval mode, and the Company tools.

## Ixora Assistant

With `IXORA_COMPANY` on (the default), `app.main` serves agno's built-in components ([deployment.md](deployment.md#company-os-and-ixora-assistant)). They are not in a pack and have no database tools of their own.

| ID | Kind | What it does |
|---|---|---|
| `superagent` | team | Ixora Assistant: chats with a person, runs any agent, team or workflow the caller may run, and holds the Company tools. Its tools act under the chatting caller's scopes. When an agent or team it runs pauses for a confirmation, it asks the person in the same chat (`continue_paused_run` in `app/assistant_approvals.py`); when the person rejects it, the server rejects the paused run's calls |
| `platform-builder` | Ixora Assistant's member | Creates agents, teams and workflows as stored components under the caller's `components:write`, next to manifests. It writes no `metadata.ixora` and edits no manifest agent (`app/company.py`) |
| `miniagent` | agent | Runs Company Routines and accepted Tasks. Never listed; a direct run is refused |

`ixora chat` opens Ixora Assistant, and `ixora teams run superagent '<message>'` runs it once. They run on the platform default model and follow a change of it. `ixora agents set-model` and the approval mode do not apply to them.

A Routine or Task run of a manifest agent runs on the connections its sources name, whoever owns them, the same connections a member reaches by running the agent directly ([auth/README.md](../auth/README.md#company-os-and-ixora-assistant)).

## IBM i example agents

The four IBM i agents are example `ixora/v3` manifests in [`ibmi-examples/ibmi-agents/<id>/`](https://github.com/ixora-ai/ibmi-examples/tree/main/ibmi-agents), not built-in agents. Anyone with `components:write` applies one on a stored IBM i connection, from a clone of that repository:

```bash
ixora agents apply ibmi-agents/ibmi-agent --connection system=acmedev
```

`ibmi-knowledge-agent` has no IBM i source and is applied without `--connection`. The folder's [README](https://github.com/ixora-ai/ibmi-examples/blob/main/ibmi-agents/README.md) lists what each agent needs from the instance. The IBM i team, [`ibmi-examples/ibmi-agents/ibmi-team`](https://github.com/ixora-ai/ibmi-examples/tree/main/ibmi-agents/ibmi-team), is a team manifest over the four agents, applied with `ixora teams apply` after them ([teams.md](teams.md#the-ibm-i-team)).

| Agent ID | Name | Toolsets | Skills | Knowledge base |
|---|---|---|---|---|
| `ibmi-agent` | IBM i Agent | general SQL, schema, CL and service toolsets | `ibmi` | none |
| `ibmi-security-agent` | IBM i Security Agent | `library_list_all`, `security_all` | 4 security skills | IBM i Security Knowledge |
| `ibmi-sysadmin-agent` | IBM i Sys Admin Agent | performance, jobs, PTFs and the sysadmin catalog | `sysadmin` | none |
| `ibmi-knowledge-agent` | IBM i Knowledge Agent | none | none | User Documents |

## Code-defined agents

The instance serves no code-defined agent. The tree still holds the modules of the agents that are not deployed ([below](#agents-in-the-tree-that-are-not-deployed)), and a pack can register one with an `agent(...)` entry. A code-defined agent with IBM i tools has no connection to run on, because only a manifest agent's sources name one, so a new IBM i capability is a manifest agent.

When `IXORA_SYSTEM_ID` is set, the ids of code-defined components get the suffix `--<id>`, and `IXORA_SYSTEM_NAME` adds ` (<name>)` to their display names. The release compose file leaves both unset. Manifest agents keep the id their manifest names.

### Models

`get_model()` in `agents/base.py` picks the default model: the one an admin stores with `ixora models default`, else `IXORA_AGENT_MODEL`, else `defaults.model` in `agent_models.yaml`, else the built-in fallback. An agent on the default model follows a change of it with no restart. The full resolution order is in [config.md](config.md#model-selection). An admin sets a code-defined agent's model across restarts with `ixora agents set-model <agent_id> <provider:model-id>`, which stores the override in `ixora.agent_wiring`. An applied example agent's model is set as any manifest agent's ([agent-builder.md](agent-builder.md#ownership-versions-and-wiring)).

### Defaults

`_AGENT_DEFAULTS` in `agents/base.py` is unpacked into every code-defined agent:

| Setting | Value |
|---|---|
| `markdown` | `True` |
| `add_datetime_to_context` | `True` |
| `search_past_sessions` | `True` |
| `num_past_sessions_to_search` | `2` |
| `add_history_to_context` | `True` |
| `num_history_runs` | `3` |
| `read_chat_history` | `True` |
| `read_tool_call_history` | `True` |
| `retries` | `3` |

Agents do not set `enable_agentic_memory`. User preferences go through the learning machine's `user_memory` store; the legacy flag would add a second `update_user_memory` tool that shadows it. See [learning.md](learning.md).

### Instructions

A code-defined agent's instructions are its **mission** file plus shared blocks. `build_instructions(*blocks, agent_id=AGENT_ID)` in `agents/utils/common.py` loads `agents/instructions/<agent-id>.md`, places it first, appends the blocks in the order given, and ends with `USER_CONTEXT`. The one mission file in the tree is `agents/instructions/ibmi-agent-builder.md`, for the IBM i Studio Agent.

Shared blocks in `agents/utils/common.py`:

| Block | Content | Used by |
|---|---|---|
| `GUARDRAILS` | Data protection, scope limits, prompt-injection defense | Studio agent |
| `FORMATTING` | Markdown style, no emojis in headings, answer first | Studio agent |
| `WEB` | The `query_web` tool and a recency rule | Studio agent |
| `USER_CONTEXT` | User-id footer; appended by `build_instructions` | all |

How to write a mission: [writing-agent-instructions.md](writing-agent-instructions.md). Which knowledge goes in instructions, tool descriptions, or skills: [AGENT_DESIGN.md](AGENT_DESIGN.md).

## IBM i tools

`ixora_tools([...toolsets])` builds an `IBMiToolkit` (`agents/tools/ibmi/`) scoped to the named toolsets. The toolkit registers a fixed set of functions, however many toolsets it is given:

- SQL and CL: `validate_sql`, `validate_and_run_sql`, `run_cl`, `discover_services`
- Schema: `list_schemas`, `list_tables`, `list_columns`, `list_related`, `describe`
- Catalog: `list_toolsets`, `list_tools`, `describe_tool`, `run_tool`, `run_write_tool`

`validate_and_run_sql`, `run_cl`, and `run_write_tool` pause the run for the user's confirmation, unless the agent's approval mode is `bypass` ([Approval mode](#approval-mode)). `run_tool` refuses a YAML tool marked `confirm: true`; that tool runs only through `run_write_tool`. `run_tool` runs only one SELECT, WITH or VALUES statement, whatever the connection's access: a tool that calls a procedure or changes data must be declared `confirm: true`. The package [README](../agents/tools/ibmi/README.md) documents each function and the security invariants.

Tool calls run in-process over Mapepire. A manifest agent's call runs on the stored connection of its `ibmi` source (`sources:`), for every caller and for schedules. A connection opens jobs with `access=read call` by default, so write SQL and write tools fail on it. Its owner allows writes with `ixora connections update <name> --option access=all`. Design and threat model: [agent-runtime/DECISIONS.md](agent-runtime/DECISIONS.md).

`query_web` is a web-research sub-agent over Parallel.ai. It works without a key; `PARALLEL_API_KEY` is used when set.

## Agent details

Each section describes an IBM i example manifest in [`ibmi-examples/ibmi-agents`](https://github.com/ixora-ai/ibmi-examples/tree/main/ibmi-agents).

### IBM i Agent

The generalist: Db2 for i SQL, schema exploration, CL commands, and web research. It is the agent to use when the request does not clearly belong to a specialist.

- It writes SQL without asking first; the confirmation gate collects approval.
- **Toolsets:** `database_investigation`, `db_utility`, `object_management`, `service_discovery`, `system_health`, `application_services`, `message_queue`, `ifs_operations`.
- **Skill:** [`ibmi`](../.skills/ibmi/). `SKILL.md` covers safety rules (read-only connections, CL through `run_cl`), which tool answers which kind of question, and IBM i gotchas. References load on demand:

| Reference | Loads for |
|---|---|
| `ibmi-conventions` | Naming, library lists, qualified names, `*PUBLIC` |
| `schema-exploration` | "What's in this library?" |
| `sql-discipline` | Non-trivial SQL, bulk operations, commit modes, plan output |
| `sql-error-diagnosis` | SQL0xxx codes, SQLSTATE classes |
| `job-investigation` | Finding and inspecting jobs, job logs, locks |
| `cl-etiquette` | Running CL safely, library qualification |
| `system-triage` | A quick five-check health pass |

### IBM i Security Agent

Investigates security posture across the 12 attack vectors in `knowledge/security/knowledge/attack_vectors/`: library list, trigger, rename, impersonation, adopted authority, `*PUBLIC` read, write, update and delete on files, `*PUBLIC` authority on commands, limited capabilities, and SQL injection.

- It uses the curated tools first, and ad-hoc SQL on request or as a fallback.
- **Toolsets:** `library_list_all` (8 tools) and `security_all` (17 tools). Two `security_all` tools write (`repopulate_special_authority_detail`, `execute_impersonation_lockdown`) and run only through `run_write_tool`.
- **Other tools:** `search_knowledge_base` (IBM i Security Knowledge; see [knowledge.md](knowledge.md)).
- **Skills:** `authority-exposure`, `attack-vectors`, `system-audit`, `audit-journal-analysis` (all in `.skills/`).

### IBM i Sys Admin Agent

Investigates jobs, job logs, errors, performance, PTF currency, and CVEs. It sends business-data exploration and general text-to-SQL to the IBM i Agent.

- It works through the operational QSYS2 services.
- **Toolsets:** `performance`, `job_management`, `troubleshooting`, `ptf_management`, `message_queue`, `storage_management`, `service_discovery`, `sysadmin_discovery`, `sysadmin_browse`, `sysadmin_search`. `system_actions` is left out on purpose: its only tool, `execute_cl_command`, writes; CL goes through `run_cl`.
- **Learning:** the shared learning machine (`learning: shared`); see [learning.md](learning.md).
- **Skill:** [`sysadmin`](../.skills/sysadmin/), with these references:

| Reference | Loads for |
|---|---|
| `job-investigation` | Finding, inspecting, and unblocking jobs; job logs; locks; hung jobs |
| `performance-triage` | CPU, memory, top consumers, temporary storage |
| `ptf-and-cve-assessment` | PTF currency, HIPER and security groups, CVE cross-reference |
| `error-diagnosis` | SQLSTATE, SQLCODE, and message ID decoding |
| `config-inspection` | CL etiquette and system-action discipline |

### IBM i Knowledge Agent

Answers IBM i questions from the User Documents knowledge base and web search. It retrieves before it answers.

- **Tools:** `search_knowledge_base` (User Documents; see [knowledge.md](knowledge.md)) and `query_web`.
- It carries no IBM i tools, so it has no `ibmi` source.

## Approval mode

An agent's approval mode decides whether its confirmation-required tools pause the run for approval:

| Mode | Effect |
|---|---|
| `confirm` (default) | A call to a confirmation-required tool pauses the run until a person approves or rejects it. |
| `bypass` | Those calls run without pausing. |

The mode applies to code-defined agents and stored agents (manifest and Studio) alike. A team takes no setting of its own: `PUT /agents/{id}/approval-mode` answers `agent_not_found` for a team id. A team leader's own tools follow the instance default (see below). It resolves in this order:

1. The agent's own setting: `ixora agents set-approval <agent_id> bypass` (`PUT /agents/{id}/approval-mode`). An admin sets any agent; the owner of a stored agent sets their own. A code-defined agent's setting is admin-only. `--clear` removes it. A `bypass` set by an owner who is not an admin applies only to the owner's own runs; anyone else who runs the agent gets the instance default. A `bypass` set by an admin, and any `confirm`, apply to every run.
2. The instance default: `ixora agents set-approval --default bypass` (`PUT /approval-mode`, admins only).
3. `confirm`.

The setting is stored in the database (`ixora.agent_wiring.approval_mode` and `approval_for`, and `ixora.runtime_settings` key `approval_mode` for the default). It is read when a run starts or continues, so a change applies to the next run in every process, with no restart. `ixora agents get`, `ixora status` and `GET /agents/{id}/runtime` show the mode the caller's runs get and whether the agent's setting or the instance default chose it (`approval.rule`: `override` or `default`). Deleting an agent drops its own setting, and `ixora components restore` does not bring it back: the restored agent uses the instance default until its setting is made again.

The mode is enforced on the server, so it holds for every way a run starts: the REST run route (streamed or not), background runs, schedules, Company Routines and Tasks, team members, workflow steps, child runs Ixora Assistant starts with `run_agent` or `run_team`, MCP and the chat client. A team member uses its own agent's mode. Under `bypass`, a child agent run Ixora Assistant starts completes without pausing, so Ixora Assistant has no `continue_paused_run` to ask.

A team leader's own tools follow the instance default, with rule `default`, for the teams Ixora knows: code-defined teams and stored teams. A team manifest's leader has no tools, so this matters only for a team made another way. A team run records it as an agent run does (`metadata.ixora_approval`, and log lines with the team id in `agent=`). Ixora Assistant (`superagent`) is a team agno builds itself, not one Ixora knows, so its own tools keep pausing whatever the default.

To stop Ixora Assistant pausing on SQL, set the instance default; to cover only a delegated agent, set the mode of that agent.

`bypass` removes plain confirmations only (agno's `requires_confirmation`). It does not change:

- user-input and external-execution pauses, or admin-required approvals (agno's `@approval`);
- describe-before-run and toolset scope in the IBM i toolkit;
- the connection a call runs on and that profile's IBM i authority;
- the components agno builds itself: Ixora Assistant (`continue_paused_run`, archive and the rest), Platform Builder and Mini Agent.

Under `bypass`, these calls run without a person seeing them first, including in schedules and Routines:

- `validate_and_run_sql`. Its statement gate follows the connection's access. `read only` allows one SELECT, WITH or VALUES statement. `read call` (the default) also allows CALL, and a CALL can run any procedure, including `QSYS2.QCMDEXC`, which runs any CL command; `cl_read_only` applies to `run_cl` only, not to a CALL through this tool. `all` turns the gate off, so any statement runs, writes included.
- `run_write_tool`.
- `run_cl` on an agent built with `cl_read_only=False`.
- An external MCP tool on a toolkit's `confirm` list.

To keep an IBM i agent under `bypass` to reads, run its source on a connection with access `read only`.

Each run under `bypass` records it:

- The run's `metadata.ixora_approval` holds `{"mode": ..., "rule": "override" | "default", "tools": [...]}`. `tools` lists every tool whose confirmation was removed in any segment of the run (a continue reads the mode again and adds to the list); `mode` and `rule` are those of the latest segment. A call to a listed tool ran without confirmation when its entry in the run's `tools` has no `confirmed` value; a call a person approved or rejected has `confirmed` set. A run that never ran under `bypass` has no such key; a caller cannot supply one when a run starts.
- The server log has one `approval.bypass agent=<id> run=<run_id> user=<user> tools=<names>` line per segment, and one `approval.bypass.call agent=<id> run=<run_id> user=<user> tool=<name>` line per call that ran without confirmation. Tool arguments are not logged.
- Who changed a setting: `approval_set_by` / `approval_set_at` on the agent's row, `updated_by` / `updated_at` on the default, an `INFO` log line, and agno's decision trail (`GET /authz/decisions`).

The run-time code is `app/_approval_mode.py` ([architecture.md](architecture.md#agno-patches)); the service and routes are `runtime/approvals.py` and `runtime/router.py`.

## Company tools

With `IXORA_COMPANY` on, every manifest agent gets `IxoraCompanyTools` (`app/company_tools.py`) when it loads (`app/_agent_load.py`), unless its manifest says `company: false`. No pack registers an agent today, so `add_company_tools` in `app/factory.py` has nothing to add at boot, and the IBM i example agents get the tools as manifest agents. Team leaders, Ixora Assistant, Platform Builder and Mini Agent do not get them.

| Tool | What it does |
|---|---|
| `list_company_goals`, `get_company_goal` | Read Goals |
| `list_goal_findings` | Read a Goal's Findings |
| `list_company_projects`, `list_company_tasks` | Read proposed and active Projects, and Tasks by status |
| `propose_company_project` | Create a Project in `proposed`, for a person to approve |
| `propose_company_task` | Create a Task in a Project's Backlog, for a person to accept |
| `report_finding` | Report a Finding on a Goal, with the run's own tool results as evidence |

- **No other writes.** The agent cannot accept, approve, transition, edit or delete a Company record.
- **Authority.** Each tool calls agno's `CompanyTools` under the run's authority, so the caller needs the scope (`projects:write` and `tasks:write`, which the member role holds, or `findings:write`, which it does not). The record's owner is the run's person: the chatting caller, the Routine's owner or the Task's starter.
- **Goal pin.** In a Routine or Task run, every tool is limited to that run's Goal; a Task with no Goal limits its run to the records with no Goal. In a chat or a plain schedule's run, the tools reach every Goal.
- **Asking first.** The toolkit's instructions tell the agent to ask the person before proposing in a chat, and to propose without asking in an unattended run.
- **Routine runs.** A Routine run proposes a Task with a `proposal_key` and `evidence_tools`, the names of the tools it called in the run whose results support the Task (`app/company_evidence.py`). The same key in the same Goal returns the Task proposed before. It also proposes a Project, which agno does not create twice under one name. It reports a Finding only when the Routine has the `report-finding` skill.
- **Task input.** A Task's executor receives the Task's brief, its evidence and the context attached to the Task. Since agno 3.3 it receives no wiki page and no Goal page unless the Task's owner or an admin attached it as context (`POST /company/tasks/{id}/context`, or through Ixora Assistant).
- **Task result.** The agent's final reply in a Task run is saved as the Task's result. There is no tool for it.
- **Connections.** The tools make no database call.

## Agents in the tree that are not deployed

- **IBM i Studio Agent** (`agents/ibmi_studio_agent.py`, id `ibmi-agent-builder`): no pack entry. See [agent-builder.md](agent-builder.md#ibm-i-studio-agent-not-deployed).
- **Archived agents** in `_archive/agents/`: about 28 experimental agents from earlier development, kept for reference. `_archive/` is excluded from lint and coverage.

## Custom agents

Users build agents from a manifest (`agent.yaml`) with `ixora agents apply`. The instance stores each one as an agno component. To give a manifest agent a knowledge base, set `knowledge:` to the base's display name, for example `knowledge: User Documents`. `POST /manifests:apply` refuses an unknown name with 400 and lists the available ones. List names with `ixora knowledge bases`. Details: [agent-builder.md](agent-builder.md).

## Add a code-defined agent

A new agent is usually a manifest ([Custom agents](#custom-agents)), and an IBM i agent is always one: the example manifests in [`ibmi-examples/ibmi-agents`](https://github.com/ixora-ai/ibmi-examples/tree/main/ibmi-agents) show the shape. A code-defined agent is an agno `Agent` module for a built-in agent that must not carry `IBMiToolkit`, because a code-defined agent has no connection to run on and the run guard refuses its runs with 409 `agent_needs_conversion`. Do not copy `agents/ibmi_studio_agent.py`: it carries `IBMiToolkit` and is kept, in no pack, for a later Studio design.

1. Create `agents/<name>.py` with `AGENT_ID`, `NAME`, `DESCRIPTION` and an agno `Agent`.
2. Write the mission in `agents/instructions/<agent-id>.md` ([writing-agent-instructions.md](writing-agent-instructions.md)).
3. Compose instructions with `build_instructions(..., agent_id=AGENT_ID)`.
4. Add an `agent(...)` entry to a pack in `app/packs/catalog/` ([`template.py`](../app/packs/catalog/template.py) shows the shape).
5. Run `make manifest`. CI fails when the component manifest is stale.
6. Add a row to the artifact index in [deployment.md](deployment.md).
7. Restart the API (`docker compose restart agentos-api`) and verify with `ixora agents list` and `ixora agents run <agent_id> '<message>'`.
