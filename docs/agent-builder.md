# Building Agents

A custom agent is a **manifest**: an `agent.yaml` file, plus the instruction and tool files it references. `ixora agents apply` sends the manifest to an instance, which compiles it to an agno agent config and stores it as a new component version. The agent runs at once; no restart.

This page covers the platform side: the manifest format, what apply stores, versions and ownership, and the SQL tool YAML format. The command reference is `docs/runtime/agents.md` in the ixora-cli repo. The server code is in `app/manifest/`. Design decisions are in [agent-runtime/DECISIONS.md](agent-runtime/DECISIONS.md).

## Build an agent

1. Create a starter folder. The folder name is the agent id.

   ```bash
   ixora agents init agents/order-holds
   ```

   This writes `agent.yaml` (one slot, `default`), `instructions.md`, and `tools/system.yaml` (one read-only tool, `system_status`).

2. Edit the manifest and tools. Run one SQL tool read-only against your own connection:

   ```bash
   ixora explore -c <connection> tool system_status agents/order-holds
   ```

3. Preview what apply would change:

   ```bash
   ixora agents diff agents/order-holds
   ```

4. Apply it:

   ```bash
   ixora agents apply agents/order-holds
   ```

5. Run it. You applied it, so your default connection (`ixora connections default <name>`) fills any unbound slot:

   ```bash
   ixora agents run order-holds 'Which orders are on credit hold?'
   ```

6. Bind its slots so other users and schedules can run it. Name one connection for a single-slot agent, or `<slot>=<connection>` for each slot:

   ```bash
   ixora agents bind order-holds <connection>
   ixora agents bind order-holds inspect=<connection> release=<connection>
   ```

## The manifest

```yaml
# yaml-language-server: $schema=https://raw.githubusercontent.com/ixora-ai/ixora/main/docs/schemas/agent-manifest.v2.schema.json
apiVersion: ixora/v2                        # optional
kind: Agent                                 # required
id: order-holds                             # required; stable
name: Order Holds                           # required
description: Reports orders stuck on hold and releases credit holds that qualify.
instructions: { file: instructions.md }     # or an inline string
model: anthropic:claude-sonnet-4-6          # a preference; used only if the instance catalog has it
reasoning_model: openai:o3                  # plans before answering; off unless the catalog has it
followup_model: anthropic:claude-haiku-4-5  # suggests follow-up prompts; off unless the catalog has it
profiles:                                   # slots; none declared means one slot, `default`
  inspect:
    description: Read orders and hold history in ORDLIB
    requires:                               # guidance: reported with the grant that fixes it, never enforced
      objects: [{ object: ORDLIB/ORDHDR, type: "*FILE", authority: "*USE" }]
  release:
    requires:
      sql_privileges: [{ privilege: EXECUTE, on: PROCEDURE ORDLIB.RELEASE_HOLD }]
      special_authorities: ["*JOBCTL"]
      function_usage: [QIBM_DB_SQLADM]
tools:
  profile: inspect                          # slot for the built-in tools, toolsets, and tools without `profile:`
  toolsets: [daily_health]                  # curated toolsets (ixora agents toolsets list)
  ibmi: { <name>: <tool> }                  # inline SQL tools
  ibmi_files: [tools/holds.yaml]            # tool files, relative to the manifest
  toolkits:                                 # external MCP servers (ixora toolkits list); calls leave the instance
    - web
    - { name: github, include_tools: [search_issues, create_issue], confirm: [create_issue] }
    - { name: jira, scope: instance }       # scope picks one; default: personal, then instance, then builtin
skills: [ibmi, {name: ops-runbook, version: 3}, {name: ibmi-shop, scope: instance}, {path: ./skills/my-skill}]
knowledge: User Documents                   # knowledge base name or id
learning: true                              # the shared learning machine
company: false                              # leave the Company tools off (default: on)
filesystem:                                 # files kept across runs (filesystems.md)
  company: read                             # the shared Company files: none (default), read, read_write
  store: { scope: shared, name: acmedev-perf, access: read_write }   # scope agent, user or shared
options: { num_history_runs: 3 }            # raw agno Agent fields under agno's names
metadata: { team: ops }
```

Rules:

- **Unknown keys are refused** at every level. The JSON Schema is `docs/schemas/agent-manifest.v2.schema.json`: `make manifest-schema` regenerates it, CI runs `make manifest-schema-check`, and every instance serves it at `GET /manifests/schema`.
- **`id`** must not contain whitespace, control characters, or any of `/ \ ? # %`, and must not be `.` or `..`. It must not be an id agno reserves for its built-in managers (`superagent`, `platform-builder`, `miniagent`, `product-manager-internal`, `os-manager-internal`, `platform-builder-internal`, `platform-manager-internal`, `company-manager-internal`): apply answers 422 `invalid_request`.
- **Slots.** Every `profile:` must name a declared slot. With several slots, a tool without `profile:` uses `tools.profile`. Without `tools.profile`, the built-in IBM i tools belong to no slot and `tools.toolsets` is refused.
- **`requires`** is guidance. Apply checks it against the bound user profile and reports what is missing. It never blocks a run.
- **Writes.** A tool with `security.readOnly: false` runs only through `run_write_tool`, which asks the user to confirm.
- **Tool files** hold a `tools:` mapping and carry no host or credentials: no `sources:` block and no `source:` key. They use no YAML anchors or aliases (`&name`, `*name`, `<<: *name`), and each appears once in `tools.ibmi_files`.
- **Size.** A referenced file may hold 256 KiB, and the bundle's files 1 MiB in all. The request that carries the bundle may hold 4 MiB of JSON, which leaves room for escaping; a larger one is refused with `413 request_too_large`. Every list, map and free-form field has a maximum: see [Limits](#limits).
- **No secrets in `instructions` or `description`.** Every reader of the agent sees them and every run sends them to the model, so apply refuses a line the secret scan flags ([skills.md](skills.md#secret-scan): token shapes, and CL or SQL password syntax such as `PASSWORD(x)`) with 400 `manifest_invalid`. Special values such as `PASSWORD(*NONE)` pass.
- **`tools.toolsets` and `tools.toolkits`** are different things. `toolsets` are curated IBM i SQL bundles that run on the IBM i through the slot's connection. `toolkits` are external MCP servers stored on the instance (`ixora toolkits add`): every call sends data to the toolkit's host, outside the instance, with the toolkit's stored credentials. A toolkit reference only narrows (`include_tools` within the toolkit's, extra `exclude_tools` and `confirm`). See [toolkits.md](toolkits.md).
- **Scopes.** Skills and toolkits live in a scope: `builtin`, `instance` (shared, written by admins), or `personal` (one person's). A name resolves for the person who applies: their personal item, then the instance one, then the builtin one. `scope:` on a reference picks one. A bare name never reaches anyone else's personal item, admins included. See [skills.md](skills.md#scopes) and [toolkits.md](toolkits.md#scopes).
- **`skills`**: a name pins its latest version in the scope it resolves to; `{name, version}` pins a version there; `owner/name` or `{name, owner}` names another member's personal skill (every member can read every skill); `{path}` folders are pushed by the CLI first, to your personal scope. See [skills.md](skills.md).
- **Model roles.** `model` answers and calls tools. `reasoning_model` plans before each answer, and `followup_model` suggests follow-up prompts after it (agno's fields of those names). Each takes `provider:model-id`. A role runs its model only while the instance catalog has it. Otherwise the role is off: the agent runs with no reasoning step or no follow-ups, never on another model. `agents diff` and `agents apply` warn about each role that is off. The catalog is read again each time the agent loads, so adding the model later turns the role on without a new apply. `ixora agents set-model` and `--model` on a run change only `model`. agno 3.2 runs a reasoning step only on a model it knows as a reasoning model (for example OpenAI `o3`, DeepSeek-R1, or an Ollama model with the `thinking` capability through the `ollama` provider; a Claude model built from `anthropic:<id>` has thinking off and is skipped); with any other model the role is set but agno skips the step.
- **`knowledge`** is a knowledge base's name (any case) or id from `ixora knowledge bases`. The compiled config stores agno's name for it, so a created base keeps working after a rename. An unknown name is a 400 that lists the available ones. See [knowledge.md](knowledge.md).
- **`options`** refuses keys that have a top-level field of their own (`name`, `description`, `instructions`, `model`, `reasoning_model`, `followup_model`, `knowledge`, `metadata`), the learning keys (`learning`, `learning_name`, `enable_learning`), the keys the compiler sets (`tools`, `dependencies`, `db`, `ixora_definition`), and the keys no stored agent carries (`filesystem`, `offload_tool_results`, `save_response_to_file`). With `learning: true`, it also refuses `enable_agentic_memory` and `update_memory_on_run`. A `followups` mapping (agno's `FollowupConfig`) is refused when it names a model or sits beside `followup_model`; `followups: true` and `num_followups` are allowed.
- **Chat history tools.** `options.read_chat_history: true` gives the agent a tool that reads the earlier turns of the current session. `options.search_chat_history: true` gives it `search_chat_history`, which finds literal text in those turns (`pattern`, with `|` between alternatives, and `context_lines`). Both read only the session the run is in. They never read another session, the person's own included; for that, set `search_past_sessions`. A caller who is not an admin cannot run in a session that someone else owns (`404`). An admin can, but agno loads the session by the admin's own user id, so the tools read none of the owner's turns. The admin's turn is stored in that session, and the owner's tools read it as they read the owner's own turns. In `agents diff`, a change to either key is a content change.
- **`options.compaction`** is stored but has no effect: agno 3.3 does not restore `compaction` when it loads a stored agent.
- **`company`** defaults to `true`: the agent loads with the Company tools while `IXORA_COMPANY` is on (read Goals, Projects and Tasks; propose a Project or a Task). `company: false` leaves them off. Changing it is a surface change in `agents diff`. See [agents.md](agents.md#company-tools).
- **`filesystem`** gives the agent the Company files (`company`) and one store of files of its own (`store`), kept across runs. A store's `scope` is `agent` (the agent's files), `user` (each user's files) or `shared` (the files of every agent that names the store). Apply refuses a shared store that its owner made private to another owner's agent (`403 file_store_private`), and a toolkit reference whose `include_tools` names one of agno's file tools beside a store. Changing it is a surface change in `agents diff`. See [filesystems.md](filesystems.md).
- **`metadata.ixora`** is reserved for the apply stamp.

### Limits

Every list, map and free-form field of the manifest has a maximum, far above real use, and so does every string a response repeats. Each entry costs memory to compile, and many cost the checks; the diff, apply and bind responses repeat a tool's name for each object its statement names, and a requirement's strings in each finding. A body past a limit is refused before the server builds its entries or compiles it, with 422 `invalid_request` that names the field and the limit (tools from `tools.ibmi_files`: 400 `manifest_invalid`). A body with more keys than its model declares is one error that counts them, and a 422 lists at most 20 errors. The largest real value is the largest found in this repository's manifests and curated tools, the sandboxes, and the CLI's reference manifest (an `ixora/v1` manifest; in its v2 form it passes every limit).

| Field | Limit | Largest real value | Why the limit holds |
|---|---|---|---|
| `profiles` | 32 | 2 | 16 times the largest |
| `requires`, all four kinds over all profiles together | 2,000 (and 2,000 per list) | 9 (4 in one list) | over 200 times the largest |
| SQL tools: `tools.ibmi` and the tools of `tools.ibmi_files` together | 1,000 | 6 | over 160 times the largest; all 176 curated tools would fit |
| one tool in `tools.ibmi` | 64 KiB as JSON | 1.7 KB | 37 times the largest |
| JSON values of all SQL tools together (each mapping, list and scalar, at any depth) | 32,768 | 109 | 300 times the largest; 11 times all 176 curated tools (2,927) |
| `tools.ibmi_files` | 256 | 3 | 85 times the largest |
| `tools.toolsets` | 256 | 2 (the CLI's reference manifest) | each named once and a known toolset: the catalogue (40) bounds it; 256 is a backstop |
| `tools.toolkits` | 256 | none used (2 built in) | each named once and in the toolkit store: the store bounds it; 256 is a backstop |
| `skills` | 256 | 3 (the CLI's reference manifest) | each in the skill store and listed once: the store bounds it (6 built in); 256 is a backstop |
| a toolkit's `include_tools`, `exclude_tools` and `confirm` | 1,024 each | none used | they name the toolkit's own tools: 13 times the 74 tools the IBM i MCP server ships (Slack offers 6) |
| `metadata` and `options` | 64 KiB each, as JSON | 20 and 52 bytes (the CLI's reference manifest) | over 1,000 times the largest; `options` holds agno settings such as `num_history_runs` and `session_state` |
| bundle files | 256 files, 256 KiB each, 1 MiB in all | 4 files | 64 times the largest |
| `ixora explore` tool request: `tools` and `files`, and `parameters` | as a manifest and its bundle; `parameters` 64 KiB as JSON | | |
| `ixora agents bind`: slots | 32 | 2 | as `profiles` |
| a tool's name (`tools.ibmi`, a tool file's `tools:`, a toolkit's tool lists) | 1,024 characters | 52 (a curated tool) | 19 times the largest |
| toolset, toolkit and skill names, and a skill's `owner` | 1,024 characters | 33 (a toolset) | 31 times the largest |
| a requirement's `object`, `type`, `authority`, `privilege`, `on` and `function_usage` | 1,024 characters each | 29 (`PROCEDURE ORDLIB.RELEASE_HOLD`) | 35 times the largest |
| `ixora agents bind`: slot and connection names | 1,024 characters | | a slot name holds at most 32 characters and a connection name 64 (`owner/name`: 129), so 1,024 is a backstop |
| `description` (the agent's and a profile's) | 2,048 characters | 149 | 13 times the largest |
| `instructions` written inline | 256 KiB, as a referenced file | 1,277 bytes (from a file; 435 inline) | 200 times the largest |
| `id`, `name`, `model`, `reasoning_model`, `followup_model`, `knowledge`, `source` | no limit of its own | | each appears once in a response; the 4 MiB body bounds it |

A tool file is parsed whole before its tools are counted: up to about 100 MiB for 256 KiB of dense YAML (nested flow lists), one file at a time. A tool that fails the SQL tools schema reports its first 20 errors, each cut to 512 characters, and says there are more. A check note keeps at most 512 characters of the IBM i's own text, with control characters escaped. A diff compares at most 5,000 lines in all line by line (both sides of `description`, `instructions` and each tool's statement); past that, a field says `changed (too large to show line by line)`, so its worst order costs 0.32 s, off the event loop.

Requests over 4 MiB are refused by the API's body limit (N6). A 4 MiB manifest at these limits is compiled and checked in about 35 MiB. Reading and refusing a body comes before any of this, whatever it holds: up to about 100 MiB traced (110 MiB of RSS growth) and 1.9 s for the worst measured (64 tools of 20,000 empty parameters, 3.7 MiB; or 1 MiB of dense YAML tool files), and the event loop lags at most 0.17 s meanwhile. The body limit bounds each request, not how many arrive at once (N6's residual, for manifests).

## What apply stores

Apply compiles the manifest into an agno agent config:

- **Tools:** the fixed IBM i toolkit surface as serialized functions of the `ibmi` toolkit: `validate_and_run_sql`, `run_cl`, `run_tool`, `run_write_tool`, `describe_tool`, `list_tools`, `list_schemas`, `list_tables`, `list_columns`, `describe`, `validate_sql`. See [registry.md](registry.md#tool-rehydration).
- **`dependencies`:** what the toolkit reads at call time.

  | Key | Holds |
  |---|---|
  | `ibmi_toolsets` | Curated toolset names |
  | `ibmi_tools` | The agent's own SQL tools as canonical YAML |
  | `ibmi_extra_tools`, `ibmi_extra_inventory` | Scope derived from `ibmi_tools` |
  | `ibmi_profiles` | Declared slots, in manifest order |
  | `ibmi_tool_profiles` | Each tool's slot |
  | `ibmi_default_profile` | `tools.profile`, when set |
  | `skills` | Pinned skills: `[{id, name, version}]` |
  | `toolkits` | Toolkits and the manifest's narrowing: `[{id, name, scope, owner?, include_tools, exclude_tools, confirm}]` (`owner` for a personal toolkit); never a URL or credential |

- **`metadata.ixora`:** the stamp: `managed_by: manifest`, the definition digest, the git source, the model preference, and `applied_by`.
- **Model roles** are not in the config. The definition records them, and the load hook builds each one while the catalog has it.
- **`ixora_definition`:** the normalized manifest, stored beside the config. The next apply compares against it. Each skill and toolkit in it carries the scope its name resolved to (and the person, for a personal one), so the same manifest applied by someone who resolves a name differently is a new version.
- **`id`:** the agent's id, so the load hook knows it before agno sets it on the loaded agent.

The shared `IBMiToolkit` resolves scope, slot, and SQL tools from the calling agent's stored `dependencies`, never from the run's `dependencies`, which a caller can override.

## Apply and diff

`POST /manifests:apply` and `POST /manifests:diff` take the same body, `{manifest, files, source: {ref, commit, dirty}, expected_version?}`. Diff writes nothing. Both answer:

```text
{agent_id, action, version, previous_version, source, previous_source, changes,
 warnings, unbound, default_connection, defaulted, covered, bind_command,
 findings, checks, suggested_requires, references, toolkits, skills}
```

- `action` is `created`, `updated`, or `unchanged`. A definition with the same digest as the current version is `unchanged` and writes nothing. A new version records its git source in the stamp and its commit as the version notes.
- `changes` are classed `content` (skills, named with their scope: `+ skill ibmi (builtin) v1`), `surface` (tools, parameters, `readOnly`, toolsets, the slot of each tool, toolkits, the scope each resolved to, and their filters: `toolkit github (personal: alice) → (instance)`), or `authority` (profiles, `requires`).
- `toolkits` lists each toolkit of the definition that runs (diff: the would-be one) as `{name, scope, owner, host, builtin}`: every call through it sends data to `host`, outside the instance. `owner` is the person for a personal toolkit, `null` otherwise.
- `skills` lists each skill the same way, as `{name, scope, owner, version}`.
- `unbound` lists slots with no binding, and `bind_command` the command that binds them. `default_connection` is your default connection, `defaulted` the unbound slots it runs for you, and `covered` whether it may run them: only the person who applied the version that runs is covered.
- `findings` check each bound slot's user profile against its `requires` (on the first apply and when `requires` changed) and carry the grant that fixes a gap. `checks` compare each tool's SQL (parsed with `QSYS2.PARSE_STATEMENT`) with its slot's `requires`. A statement whose parse result is over 128 KiB, which is about 45 objects (each table, view and routine, and each use of a function, counts as one), is not checked; its note says so, and the apply is not affected. All 176 curated tool statements name 313 objects together, and at most 7 each. A diff runs its check queries 8 at a time. A tool or table lookup that waits more than 30 s for its turn is not checked, with one note for its profile (`not checked: timed out ...`). One run of the checks (a diff, apply or bind) checks at most 2,000 declared requirements, tools and objects together: first what each profile declares, in profile and list order; then the free-form tools; then the other tools, in tool-name order, each counting the objects its statement names, and at least one. The authority checks (`findings`) check at most 2,000 requirements of their own. Past either cap the rest are not checked, with one note per profile that says how many of its tools and declared requirements were left, and none of that profile's declarations is reported as unused. A person's diffs, applies and binds run their checks two at a time, and each keeps its place until its response has been read; a third goes ahead unchecked, with a note (`not checked: 2 other diffs, applies or binds of yours are running their checks ...`). Requests over 4 MiB are refused by the API's body limit (N6). A manifest at the real limits fits: its bundle files hold 1 MiB in all, which JSON escaping makes about twice as long for ordinary text (at most three times for printable text a client escapes to ASCII; a control character takes six bytes), and skills are not in the request (the CLI pushes them to the skill store first, and the manifest names them). So what one person's checks can hold is 2 × (2,000 declared requirements, tools or objects × about 4.5 KiB each with short names, up to about 11 KiB with names and requirement strings at their 1,024-character [limits](#limits), each with its row, table names, reference and part of the response, + 2,000 authority requirements × about 340 bytes) + 2 × 8 × 128 KiB of replies being read: about 21 MiB, and up to about 45 MiB at the string limits. Reading and compiling a request comes on top, and each request pays for its own: about 35 MiB for a 4 MiB manifest at the [limits](#limits), and up to about 100 MiB to read and refuse any 4 MiB body (N6's residual). Measured through the route: one diff at the cap, 9 MiB; with 37 tools of 1,020-character names, a 4.8 MiB response in 12.5 MiB (16 MiB with every object in its own schema); with 2,000 declared objects of 1,020-character names, a 4.3 MiB response in 22 MiB; two diffs at the cap and one 4 MiB diff at the limits at once, 38 MiB. Many people's checks add up with the number of people. `suggested_requires` and `references` say what each slot's tools use. All four are warnings only; diff returns them for an unchanged definition too.

Refusals:

| Status | Error | When |
|---|---|---|
| 400 | `manifest_invalid` | The bundle is invalid; the message names the path |
| 403 | `not_agent_owner` | The agent exists and you are neither its owner nor an admin, even when nothing changed |
| 409 | `version_conflict` | `expected_version` is not current; the body carries `current_version` |
| 409 | `agent_id_taken` | The id belongs to a code-defined agent or a stored agent no manifest defines |
| 409 | `agent_archived` | The id belongs to an archived agent you can see: yours, one with no owner, or (for an admin) anyone's |
| 409 | `agent_id_taken` (`'<id>' is not available`) | The id belongs to another member's draft or archived component, which you cannot see |

## Ownership, versions, and wiring

The first apply makes the caller the agent's **owner** (agno's `components.user_id`: the person, or `sa:<name>` for a service account). Only the owner or an admin can apply to it, roll it back, bind its slots, set its model, or delete (archive) it; anyone else gets 403 `not_agent_owner`. Only the owner or an admin can restore it. Apply writes published versions, so every member can see and run the agent. These routes read the agent as agno's do: a draft is its owner's, and anyone else gets 404 `agent_not_found` for it. `GET /agents/{id}/versions` lists a published agent's draft versions only to its owner and admins; other callers see its published versions.

| Action | Route | CLI |
|---|---|---|
| List versions with stage, git source and model preferences (`model`, `reasoning_model`, `followup_model`) | `GET /agents/{id}/versions` | `ixora agents versions <id>` |
| Make a published version current | `POST /agents/{id}/versions/{version}/current` | `ixora agents rollback <id> <version>` |
| Fill profile slots with connections | `PUT /agents/{id}/bindings` | `ixora agents bind <id> <slot>=<connection> ... [--allow-override]` |
| Set or clear the default model | `PUT /agents/{id}/model` (`{"model": null}` clears) | `ixora agents set-model <id> <provider:model-id>` or `--clear` |
| Pick a model for one run | `model` form field on the run | `ixora agents run <id> '<message>' --model <provider:model-id>` |
| Archive (agents only; a team or workflow id is 404 `agent_not_found`, archive it with `DELETE /components/{id}`. A live team that pins the agent blocks it with 409; for a member only their own teams count, as on agno's route) | `DELETE /agents/{id}` | `ixora agents delete <id>` |

- Rollback leaves bindings in place. It answers 400 `invalid_version` for a version that is not published or that pins an archived member, and 404 `agent_not_found` or `version_not_found`.
- Only a connection's owner can bind it. A binding covers the definition its owner consented to: when someone else changes the tool surface (tools, toolsets, toolkits with their scope and filters), the slot reads as unbound until the owner binds again.
- `--allow-override` lets each person run the bound slots on their own default connection; schedules and service accounts keep the binding. It is refused while the agent uses a personal toolkit. See [agent-runtime](agent-runtime/README.md#runs-and-schedules).
- Bindings and the model override are instance wiring. They persist across applies and restarts.
- Delete archives the agent, disables its schedules, and forgets its bindings, its model override and its approval mode. The id stays reserved. `ixora components restore <id>` brings the agent back. Its schedules stay disabled until you resume each one with `ixora schedules resume <id>` (after `ixora features enable schedules`). Bind it again after a restore, and set the model and approval mode again if it had its own (until then it uses the instance defaults). A delete is refused with 409 while a live team still includes the agent.
- agno's routes that edit a definition directly (`PATCH /components/{id}`, `POST /components/{id}/configs`, `PATCH /components/{id}/configs/{version}`) answer 409 `definition_managed` for a manifest agent. agno's own rollback, `POST /components/{id}/configs/{version}/set-current`, answers the same for an `ixora/v3` agent, because only `ixora agents rollback` checks its sources and restarts its Toolbox process.
- No stored agent or team carries `filesystem`, `offload_tool_results` or `save_response_to_file`. A stored `filesystem` or `save_response_to_file` names files on the API host or in any database schema; offloaded tool results are stored unmasked ([architecture.md](architecture.md#redaction)). `POST /components` and the routes above answer 400 `config_refused` for a body or config that sets one. A row stored earlier loads without them, and the API logs a warning naming the component.
- A stored `learning` is `true`, `false`, or a learning machine of the instance (`{"name": "ixora"}`). An inline learning config answers 400 `config_refused`: agno would import each store's `schema` by the path it names. A row stored earlier loads without it.
- A stored tool dict's `requires_confirmation`, `external_execution` and `approval_type` have no effect: each tool pauses as the live toolkit's tool does ([registry.md](registry.md#tool-rehydration)).
- agno's `POST /components` answers 409 "This component is excluded from the registry" for an id agno reserves for its built-in managers (the list under [The manifest](#the-manifest)).
- A stored agent's or team's `model`, `reasoning_model` and `followup_model` (also `followups.model`) must be in the instance catalog (`GET /models`). `POST /components` and the routes above answer 400 `model_not_in_catalog` for a body or config that names another model. A row stored earlier with such a model does not load (422 on a run) until its model is changed or an admin adds it to the catalog.
- Every stored agent, team and workflow runs on the instance database. A `db` in a body or config may only name it (`{"id": "agentos-db"}`, or its full serialized form): one with its own `db_url`, `db_file`, `type`, schema, id or table names answers 400 `config_refused`. agno would otherwise open that database and store the component's sessions and runs there, unmasked. A row stored earlier runs on the instance database whatever its `db` names, and the API logs a warning.

## Database sources (`ixora/v3`, prototype)

An `ixora/v3` manifest carries its own database connections under `sources`, in MCP Toolbox for Databases' YAML schema, and its tools under `tools`, keyed by name. A source of `type: ibmi` runs natively over Mapepire on a managed connection; every other type runs in a Toolbox child process that the API starts for the agent on first use and stops when it is idle. `ixora agents apply` creates, updates and removes the sources, so a v3 agent needs no `connections add` and no `agents bind`. The schema is [`agent-manifest.v3.schema.json`](schemas/agent-manifest.v3.schema.json), and [`examples/toolbox`](../examples/toolbox) holds four complete agents.

```yaml
apiVersion: ixora/v3
kind: Agent
id: postgres-sales
name: Sales Analyst
sources:
  shop:
    type: postgres
    host: tb-demo-pg
    port: 5432
    database: shop
    user: shop_ro
    password: ${SHOP_RO_PASSWORD}   # the CLI reads the value from the shell; the vault stores it
tools:
  top_customers:
    type: postgres-sql
    source: shop
    description: Customers ranked by revenue.
    statement: SELECT ... LIMIT $1
    parameters: [{ name: limit, type: integer, description: Rows to return }]
prebuilt:
  - source: shop
    toolsets: [data, monitor]       # `ixora agents prebuilt postgres` lists them
    exclude: [execute_sql]
```

The manifest and the database login decide what such an agent can do. The manifest picks the sources, tools and prebuilt toolsets, leaves tools off with `exclude`, and makes a tool pause for approval with `confirm`. For `access: read_only` (the default) the renderer also sets the connection's read-only session default (Postgres `default_transaction_read_only`, MySQL `transaction_read_only`, SQLite `mode=ro`), but SQL can change that setting, so only a read-only login keeps a source read-only. The IBM i path is unchanged.

A `type: sqlite` source is for admins only, because a SQLite file has no login: the API process's own files are its boundary, and `ATTACH` (through `execute_sql` or a tool statement) can create and write any file that process can write, whatever `access` says. A member's database source must name a single host name or IP address that resolves. Its `host`, and the host of a URL field (`uri`, `url`, `baseUrl`, `base_url`, `apiEndpoint`) or an address field (`address`, `addresses`), is resolved when the manifest is applied, and the apply is refused when any address is loopback, unspecified or link-local, or belongs to one of the stack's own services (such as `agentos-db`) or to the API's own container. A list of hosts, a port inside `host`, and a `queryParams` key that names another host (`host`, `hostaddr`, `service`, `servicefile`) are refused as well. Two cases are not checked: the child resolves the host again when it connects, so DNS that answers differently by then is not caught, and DSN or descriptor fields such as Oracle's `connectionString` are not parsed. A credential written as literal text (a password, key, token, cookie or auth field, any value under `headers`, or a URL's password) draws an apply warning, and reads `***` in `GET /agents/{id}/sources` and, for anyone but the owner and admins, in agno's `GET /components/{id}/configs` routes. The instance keeps each `${NAME}` value in its vault and reuses a kept value only for a source whose document, values and pin are unchanged, so an apply that moves a source must send its values again. An apply restarts the agent's Toolbox child only when the configuration or the values it loads changed.

| Route | CLI | Answers |
|---|---|---|
| `GET /agents/{id}/sources` | `ixora agents sources <id>` | Each source with its type, engine, managed connection, document (references as text), the `${NAME}`s it uses, its state and its tools. For the owner and admins, an ibmi source also carries `endpoint`, `{"host": ..., "port": ...}` as its managed connection stores them (the host resolved and normalized); it is `null` for a Toolbox source, for an ibmi source with no connection, and for other callers |
| `POST /agents/{id}/sources:check` | `ixora agents sources check <id>` | The same rows with `ok` and `detail`, after connecting to each source now (owner or admin) |
| `POST /agents/{id}/tools/{tool}:call` | `ixora agents call <id> <tool> -p key=value` | `{tool, source, rows}` from one Toolbox tool, run without a model and without a `confirm` pause (owner or admin) |
| `GET /toolbox/prebuilt`, `GET /toolbox/prebuilt/{type}` | `ixora agents prebuilt [type]` | The prebuilt toolsets of each source type, and with a type each tool's description |

| Status | `error_id` | When |
|---|---|---|
| 400 | `secret_missing` / `secret_invalid` | A `${NAME}` has no value (sent, or stored for an unchanged source), or one Toolbox cannot take (empty, or a control character such as a tab or a line break) |
| 403 | `sqlite_admin_only` | A member declared a `type: sqlite` source |
| 400 | `source_host_refused` | A member's source host is not a single host, does not resolve, or resolves to a loopback or local address or to the stack's own services; or its `queryParams` name another host |
| 400 | `source_pin_required` | A new ibmi source came without a certificate pin |
| 409 | `connection_managed` | A connections command on a connection a manifest manages, or a bind of it into another agent |
| 409 | `sources_changed` | A rollback to a version whose sources differ. A run that would load an agent at a version whose Toolbox sources or tools differ from the current ones: a run pinned with `version` (read as agno reads it, so `" 1"` and `"1.0"` are version 1), a continued run that started pinned (agno continues it on that version), or a run of a stored team or workflow whose link pins such a version of a member or step. Save the team or workflow again to pin the current version |
| 404 | `tool_not_found` / `type_not_found` | A call of a tool the agent's Toolbox sources do not run; a type with no prebuilt tools |
| 422 | `toolbox_rejected` | Toolbox refused the configuration at apply: a bad field, an unreachable database or a refused login (secret values masked) |
| 422 | `tool_error` | A direct tool call failed, for example a write the database refused |
| 501 | `toolbox_not_installed` | The image has no Toolbox binary (ppc64le) |
| 502 | `toolbox_unavailable` | The agent's Toolbox child cannot start; a run or continued run of the agent, or of a stored team or workflow with such a member or step, is refused before it streams |

Delete archives the agent and removes its sources, secrets, managed connections and child. After `ixora components restore <id>`, apply the manifest again to recreate them. Removing a user also removes the sources of another user's agent when that agent uses a secret or a managed connection the removed user owns (an admin who applied a member's agent owns them); the removal lists those agents in `sources_forgotten`, and each needs an apply with its secrets again.

## SQL tool YAML

Tools use the sql-tools-config format, validated against `tools/sql-tools-config.schema.json`. The API runs them in-process over Mapepire, on the connection that fills the tool's slot.

```yaml
tools:
  tool_name:
    description: "What the tool returns and when to use it"
    statement: |
      SELECT column FROM table
      WHERE field = :param_name
      FETCH FIRST :limit ROWS ONLY
    parameters:
      - name: param_name
        type: string
        required: true
        description: "What this parameter filters"
      - name: limit
        type: integer
        default: 50
    security:
      readOnly: true
```

- `profile: <slot>` names the tool's slot.
- `enabled: false` hides a tool.
- Parameters are bound as `?` markers, never as literal SQL text. `enum`, `min`/`max`, `minLength`/`maxLength`, `pattern`, and `itemType` are checked before the statement runs. An `array` parameter expands to `IN (?, ?, ...)`.
- `sensitive: true` on a parameter marks its value as a secret (a password or a key, at most 1,024 characters): once the tool runs, the value is masked as `********` in the logs, and in the stored run rows of the run that passed it, however the run ends: except a run with no user (an eval, an unowned schedule), and a run continued after a restart or after the bounds dropped its values ([architecture.md](architecture.md#redaction)). Its spans are masked on a best-effort basis; architecture.md lists the spans that can still hold it. The session row and other runs keep it as typed. A confirmation-gated call's arguments are stored unmasked while it waits for the user.
- `security.readOnly: false` makes it a write tool (`run_write_tool` only). A tool whose statement is not one SELECT, WITH or VALUES, a CALL included, must be one: `run_tool` refuses it on every connection, and `apply` warns about it.

How to write good descriptions: [AGENT_DESIGN.md](AGENT_DESIGN.md#2-tool-descriptions). The curated repo tools in `tools/*.yaml` use the same format; see [registry.md](registry.md#yaml-tools-are-not-in-the-registry).

## IBM i Studio Agent (not deployed)

`agents/ibmi_studio_agent.py` (id `ibmi-agent-builder`, mission `agents/instructions/ibmi-agent-builder.md`) is a conversational builder on agno's `StudioTools`. It is in the tree but has no pack entry, so no instance serves it. `IXORA_ENABLE_BUILDER` (default `true`) does not load it; the flag only creates the legacy `IXORA_USER_TOOLS_DIR` directory.

What it does when wired into a pack:

1. Explores the target system through `IBMiToolkit` and drafts SQL tools, validating each with `validate_sql`.
2. Validates the tool YAML with `create_tool_yaml`, which returns the canonical YAML without storing it.
3. Creates the agent with `create_agent(..., toolsets=[...], ibmi_tools_yaml=...)`. The config comes from the same helpers the manifest compiler uses (`agents/tools/ibmi_studio_shared.py`), so the tools, `dependencies`, and learning wiring match a manifest agent's.

Its tools:

| Tool | Purpose |
|---|---|
| `IBMiToolkit` | Introspection and SQL |
| `IBMiStudioTools` (`agents/tools/ibmi_studio.py`) | Inherited from `StudioTools`: `list_components`, `get_component`, `run_agent`, `archive_component`, `restore_component`, `list_versions`, `publish_component`, `set_current_version`, `delete_version`, `validate_component`, `list_learning`. Added: `create_agent`, `edit_agent`, `get_tool_yaml_schema`, `create_tool_yaml`, `get_agent_tools`, `list_available_toolsets`, `list_available_databases`, `list_available_models` |
| `UserFeedbackTools`, `UserControlFlowTools` | Ask the user a multiple-choice or free-text question |
| `query_web` | Web research |

`create_agent`, `edit_agent`, `create_tool_yaml`, `archive_component`, and `delete_version` pause for the user's confirmation.

An agent it creates declares no profiles, so it has one slot, `default`. The config records no author, so no caller's default connection covers it: it runs only after `ixora agents bind <id> <connection>`. Its model cannot be overridden (`PUT /agents/{id}/model` answers 409 `model_not_overridable`).
