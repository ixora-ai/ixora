# Building Agents

A custom agent is a **manifest**: one Markdown file, `agent.md`. Its YAML front matter holds the settings, the database sources and the SQL tools, and its body is the agent's instructions. `ixora agents apply` sends the manifest to an instance, which compiles it to an agno agent config and stores it as a new component version. The agent runs at once; no restart.

This page covers the platform side: the manifest format, what apply stores, versions and ownership, and the SQL tool YAML format. The command reference is `docs/runtime/agents.md` in the ixora-cli repo. The server code is in `app/manifest/`. Design decisions are in [agent-runtime/DECISIONS.md](agent-runtime/DECISIONS.md).

## Build an agent

1. Create a starter folder. The folder name is the agent id.

   ```bash
   ixora agents init agents/order-holds --source-type ibmi
   ```

   This writes `agent.md`. `--source-type` is required and picks the type of the starter's one inline source: `postgres`, `mysql`, `sqlite` or `ibmi`. With `ibmi`, the manifest has one inline `ibmi` source named `main` and one read-only tool, `system_status`.

2. Edit the manifest and tools. Run one SQL tool as one of your connections or an instance connection (read-only on an IBM i; on another type, limited by the login's grants):

   ```bash
   ixora explore -c <connection> tool system_status agents/order-holds
   ```

3. Preview what apply would change:

   ```bash
   ixora agents diff agents/order-holds
   ```

4. Apply it. Either fill in the inline source, or run the source on a stored connection:

   ```bash
   ixora agents apply agents/order-holds --connection main=<connection>
   ```

5. Run it. Its tools run on the connection its source names, for every user and schedule:

   ```bash
   ixora agents run order-holds 'Which orders are on credit hold?'
   ```

## The manifest

Every manifest is `ixora/v3`; [Database sources](#database-sources-ixorav3-prototype) shows its format, and an `ixora/v2` manifest is refused with 400 `manifest_invalid`.

A manifest file takes one of two forms, and both make the same agent:

| File | Settings, sources and tools | Instructions |
|---|---|---|
| `agent.md`, the form to use by default | The YAML front matter | The body. `instructions` in the front matter, inline or `{file: <path>}`, is added after it |
| `agent.yaml` | The whole file | `instructions`, inline or `{file: <path>}` |

The instance takes a JSON bundle and never sees the Markdown: the CLI and the Python SDK send the body as the bundle's `instructions` string. Keep the SQL tools in the front matter so that one file defines the agent, and link skills as folders. `tool_files` is for an agent with more tools than you want in one file.

Rules:

- **Unknown keys are refused** at every level. The JSON Schema is `docs/schemas/agent-manifest.v3.schema.json`: `make manifest-schema` regenerates it, CI runs `make manifest-schema-check`, and every instance serves it at `GET /manifests/schema`.
- **`id`** must not contain whitespace, control characters, or any of `/ \ ? # %`, and must not be `.` or `..`. It must not be an id agno reserves for its built-in managers (`superagent`, `platform-builder`, `miniagent`, `product-manager-internal`, `os-manager-internal`, `platform-builder-internal`, `platform-manager-internal`, `company-manager-internal`): apply answers 422 `invalid_request`.
- **`requires`** is guidance. Apply checks it against the user profile of the source's connection and reports what is missing. It never blocks a run.
- **Writes.** A tool with `confirm: true` runs only through `run_write_tool`, which asks the user to confirm.
- **Tool files** hold only a `tools:` mapping, so they carry no host or credentials and no `sources:` block. Each tool in a file names its `type` and `source` as a tool in the manifest does. Tool files use no YAML anchors or aliases (`&name`, `*name`, `<<: *name`), and each appears once in `tool_files`.
- **Size.** A referenced file may hold 256 KiB, and the bundle's files 1 MiB in all. The request that carries the bundle may hold 4 MiB of JSON, which leaves room for escaping; a larger one is refused with `413 request_too_large`. Every list, map and free-form field has a maximum: see [Limits](#limits).
- **No secrets in `instructions` or `description`.** Every reader of the agent sees them and every run sends them to the model, so apply refuses a line the secret scan flags ([skills.md](skills.md#secret-scan): token shapes, and CL or SQL password syntax such as `PASSWORD(x)`) with 400 `manifest_invalid`. Special values such as `PASSWORD(*NONE)` pass.
- **`prebuilt` and `toolkits`** are different things. `prebuilt` entries are ready-made database tools for a source (the curated IBM i SQL toolsets, or a Toolbox type's prebuilt toolsets) that run through the source's connection. `toolkits` are external MCP servers stored on the instance (`ixora toolkits add`): every call sends data to the toolkit's host, outside the instance, with the toolkit's stored credentials. A toolkit reference only narrows (`include_tools` within the toolkit's, extra `exclude_tools` and `confirm`). See [toolkits.md](toolkits.md).
- **Scopes.** Skills and toolkits live in a scope: `builtin`, `instance` (shared, written by admins), or `personal` (one person's). A name resolves for the person who applies: their personal item, then the instance one, then the builtin one. `scope:` on a reference picks one. A bare name never reaches anyone else's personal item, admins included. See [skills.md](skills.md#scopes) and [toolkits.md](toolkits.md#scopes).
- **`skills`**: a name pins its latest version in the scope it resolves to; `{name, version}` pins a version there; `owner/name` or `{name, owner}` names another member's personal skill (every member can read every skill); `{path}` folders are pushed by the CLI first, to your personal scope. See [skills.md](skills.md).
- **Model roles.** `model` answers and calls tools. `reasoning_model` plans before each answer, and `followup_model` suggests follow-up prompts after it (agno's fields of those names). Each takes `provider:model-id`. A role runs its model only while the instance catalog has it. Otherwise the role is off: the agent runs with no reasoning step or no follow-ups, never on another model. `agents diff` and `agents apply` warn about each role that is off. The catalog is read again each time the agent loads, so adding the model later turns the role on without a new apply. `ixora agents set-model` and `--model` on a run change only `model`. agno 3.2 runs a reasoning step only on a model it knows as a reasoning model (for example OpenAI `o3`, DeepSeek-R1, or an Ollama model with the `thinking` capability through the `ollama` provider; a Claude model built from `anthropic:<id>` has thinking off and is skipped); with any other model the role is set but agno skips the step.
- **`knowledge`** is a knowledge base's name (any case) or id from `ixora knowledge bases`. The compiled config stores agno's name for it, so a created base keeps working after a rename. An unknown name is a 400 that lists the available ones. See [knowledge.md](knowledge.md).
- **`options`** refuses keys that have a top-level field of their own (`name`, `description`, `instructions`, `model`, `reasoning_model`, `followup_model`, `knowledge`, `metadata`), the learning keys (`learning`, `learning_name`, `enable_learning`), the keys the compiler sets (`tools`, `dependencies`, `db`, `ixora_definition`), and the keys no stored agent carries (`filesystem`, `offload_tool_results`, `save_response_to_file`; the manifest's `offload` turns offloading on). With a written `learning` on (`true`, `shared` or `isolated`), it also refuses `enable_agentic_memory` and `update_memory_on_run`; with `learning` left out, those keys turn learning off. A `followups` mapping (agno's `FollowupConfig`) is refused when it names a model or sits beside `followup_model`; `followups: true` and `num_followups` are allowed.
- **Chat history tools.** `options.read_chat_history: true` gives the agent a tool that reads the earlier turns of the current session. `options.search_chat_history: true` gives it `search_chat_history`, which finds literal text in those turns (`pattern`, with `|` between alternatives, and `context_lines`). Both read only the session the run is in. They never read another session, the person's own included; for that, set `search_past_sessions`. A caller who is not an admin cannot run in a session that someone else owns (`404`). An admin can, but agno loads the session by the admin's own user id, so the tools read none of the owner's turns. The admin's turn is stored in that session, and the owner's tools read it as they read the owner's own turns. In `agents diff`, a change to either key is a content change.
- **`options.compaction`** is stored but has no effect: agno 3.3 does not restore `compaction` when it loads a stored agent.
- **`company`** defaults to `true`: the agent loads with the Company tools while `IXORA_COMPANY` is on (read Goals, Projects, Tasks and Findings; propose a Project or a Task; report a Finding). `company: false` leaves them off. Changing it is a surface change in `agents diff`. See [agents.md](agents.md#company-tools).
- **`allow_override`** defaults to `false`. `true` lets a person who runs the agent name another connection of a source's type for one run (`ixora agents run --connection <source>=<name>`). See [agent-runtime/README.md](agent-runtime/README.md).
- **`learning`** defaults to `true`: the agent saves to its own namespace and also reads the instance base. `learning: false` turns it off, and `shared` or `isolated` choose another namespace. An agent id with `.` that leaves `learning` out runs as `shared`. See [learning.md](learning.md#namespaces).
- **`filesystem`** gives the agent the Company files (`company`) and one store of files of its own (`store`), kept across runs. Left out, it is `company: read_write` and the instance's shared store `notes`; `company: read` or `none` and `store: none` opt out. A store's `scope` is `agent` (the agent's files), `user` (each user's files) or `shared` (the files of every agent that names the store). Apply refuses a shared store that its owner made private to another owner's agent (`403 file_store_private`), and a toolkit reference whose `include_tools` names one of agno's file tools beside a written store; beside the default store, apply leaves the store off and warns. Changing it is a surface change in `agents diff`. See [filesystems.md](filesystems.md).
- **`offload`** stores a large tool result instead of sending it to the model whole. See [Result offloading](#result-offloading).
- **`metadata.ixora`** is reserved for the apply stamp.

### Result offloading

With offloading on for a tool, a result longer than the threshold (16,000 characters by default) is stored, and the model gets a preview with the result's size and id. The agent also gets agno's `read_result` and `search_result` tools, which read the stored result a page at a time or search it. A failed call, a short result, and a result that ends the run stay inline. This is agno's result offloading (`offload_tool_results`); the manifest chooses which tools use it.

Offloading on for every tool, with one tool kept inline:

```yaml
offload:                 # every tool; or `true` for the defaults
  threshold_chars: 4000
  ttl: 12h               # s, m, h or d; default: kept until the session is deleted
tools:
  list_orders:
    type: postgres-sql
    source: shop
    description: Orders of one customer.
    statement: SELECT * FROM orders WHERE customer_id = $1
    parameters:
      - { name: customer_id, type: integer, description: The customer. }
    offload: false       # this tool opts out
```

Offloading on for named tools only (no agent-level `offload`):

```yaml
tools:
  order_history:
    type: postgres-sql
    source: shop
    description: Every order line.
    statement: SELECT * FROM order_lines
    offload: true
prebuilt:
  - source: shop
    toolsets: [data]
    offload: [execute_sql]
```

- **Agent level.** `offload: true`, or a mapping with `threshold_chars` and `ttl`, turns offloading on for every tool, and a tool under `tools` opts out with `offload: false`. A prebuilt tool cannot opt out: with offloading on for the agent, every prebuilt tool offloads, and a prebuilt entry's `offload` list adds nothing. `offload: false` turns it off for every tool, and apply warns about a tool that sets `offload: true` beside it.
- **Tool level.** With no agent-level `offload`, only the tools that set `offload: true` and the prebuilt tools that an entry's `offload` list names are offloaded, at the default threshold. This works for Toolbox tools, `ibmi-sql` tools, the tools of an IBM i YAML toolset, and the built-in IBM i tools of a reserved toolset (`sql`, `discovery`, `cl`). A prebuilt `offload` name must be a tool the entry attaches.
- **IBM i YAML tools** run through `run_tool` or `run_write_tool`. The store reads the YAML tool's name from the call's `tool_name` argument, so `offload` on one YAML tool never offloads another, nor a built-in IBM i tool of the same name.
- **Storage.** The payload is a file in `fs.agno_fs`, in a namespace per session, and its index row is in `ai.agno_tool_results`. Both are masked on write, and again when the run ends ([architecture.md](architecture.md#redaction)). Deleting the session deletes its stored results. A `ttl` is not a hard lifetime: agno deletes expired results the next time an agent with a `ttl` stores a result, and until then an expired result can still be read. A model reads a stored result only from the session that stored it.
- **Teams.** A team leader never offloads: a team manifest has no `offload`, and a stored team cannot set it. A member agent with offloading keeps its own store inside the team, so its large tool results are stored and it reads them back itself. The leader has no `read_result` tool and gets only the member's answer.
- **Refused.** `offload` beside `options.compress_tool_results` (agno cannot run both), a `ttl` without a unit, and a prebuilt `offload` name the entry does not attach.
- **`agents diff`** shows a change to any `offload` key as a content change. `GET /agents/{id}/inspect` shows `offload_tool_results` with the manifest as its source: `default` (on for every tool or not), the agent functions (`tools`) and IBM i YAML tools (`yaml_tools`) that differ from it, and the threshold and lifetime when set.

### Limits

Every list, map and free-form field of the manifest has a maximum, far above real use, and so does every string a response repeats. Each entry costs memory to compile, and many cost the checks; the diff and apply responses repeat a tool's name for each object its statement names, and a requirement's strings in each finding. A body past a limit is refused before the server builds its entries or compiles it, with 422 `invalid_request` that names the field and the limit (tools from `tool_files`: 400 `manifest_invalid`). A body with more keys than its model declares is one error that counts them, and a 422 lists at most 20 errors. The largest real value is the largest found in this repository's manifests and curated tools, the sandboxes, and the CLI's reference manifest (an `ixora/v1` manifest; in its v2 form it passes every limit).

| Field | Limit | Largest real value | Why the limit holds |
|---|---|---|---|
| `requires`, all four kinds over all sources together | 2,000 (and 2,000 per list) | 9 (4 in one list) | over 200 times the largest |
| Tools: `tools` and the tools of `tool_files` together | 1,000 | 6 | over 160 times the largest; all 176 curated tools would fit |
| one tool in `tools`, and one source document without its `requires` | 64 KiB as JSON | 1.7 KB | 37 times the largest |
| JSON values of all tools together, `tools` and `tool_files` (each mapping, list and scalar, at any depth) | 32,768 | 109 | 300 times the largest; 11 times all 176 curated tools (2,927) |
| `tool_files` | 256 | 3 | 85 times the largest |
| `prebuilt` | 256 | 2 (the CLI's reference manifest) | each names a source and known toolsets: the sources and the catalogues bound it; 256 is a backstop |
| `toolkits` | 256 | none used (2 built in) | each named once and in the toolkit store: the store bounds it; 256 is a backstop |
| `skills` | 256 | 3 (the CLI's reference manifest) | each in the skill store and listed once: the store bounds it (6 built in); 256 is a backstop |
| a toolkit's `include_tools`, `exclude_tools` and `confirm` | 1,024 each | none used | they name the toolkit's own tools: 13 times the 74 tools the IBM i MCP server ships (Slack offers 6) |
| `metadata` and `options` | 64 KiB each, as JSON | 20 and 52 bytes (the CLI's reference manifest) | over 1,000 times the largest; `options` holds agno settings such as `num_history_runs` and `session_state` |
| bundle files | 256 files, 256 KiB each, 1 MiB in all | 4 files | 64 times the largest |
| `ixora explore` tool request: `definition` (the one tool as the manifest writes it) and `parameters` | 64 KiB as JSON each | | |
| a tool's name (`tools.ibmi`, a tool file's `tools:`, a toolkit's tool lists) | 1,024 characters | 52 (a curated tool) | 19 times the largest |
| toolset, toolkit and skill names, and a skill's `owner` | 1,024 characters | 33 (a toolset) | 31 times the largest |
| a requirement's `object`, `type`, `authority`, `privilege`, `on` and `function_usage` | 1,024 characters each | 29 (`PROCEDURE ORDLIB.RELEASE_HOLD`) | 35 times the largest |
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
  | `sources` | Each source's type, connection id, whether it is inline, and access |
  | `ibmi_tool_sources` | The source of each `ibmi-sql` tool |
  | `ibmi_default_source` | The source of the `prebuilt` entry for the built-in IBM i tools |
  | `skills` | Pinned skills: `[{id, name, version}]` |
  | `toolkits` | Toolkits and the manifest's narrowing: `[{id, name, scope, owner?, include_tools, exclude_tools, confirm}]` (`owner` for a personal toolkit); never a URL or credential |

- **`metadata.ixora`:** the stamp: `managed_by: manifest`, the definition digest, the git source, the model preference, and `applied_by`.
- **Model roles** are not in the config. The definition records them, and the load hook builds each one while the catalog has it.
- **`ixora_definition`:** the normalized manifest, stored beside the config. The next apply compares against it. Each skill and toolkit in it carries the scope its name resolved to (and the person, for a personal one), so the same manifest applied by someone who resolves a name differently is a new version.
- **`id`:** the agent's id, so the load hook knows it before agno sets it on the loaded agent.

The shared `IBMiToolkit` resolves scope, source, and SQL tools from the calling agent's stored `dependencies`, never from the run's `dependencies`, which a caller can override.

## Apply and diff

`POST /manifests:apply` and `POST /manifests:diff` take the same body, `{manifest, files, source: {ref, commit, dirty}, expected_version?}`. Diff writes nothing. Both answer:

```text
{agent_id, action, version, previous_version, source, previous_source, changes,
 warnings, owner, findings, checks, suggested_requires, references, toolkits,
 skills, sources, lends}
```

- `owner` is the agent's owner (agno's `components.user_id`), or the caller when the apply creates the agent. An apply never changes it. When an admin's apply or diff changes an agent that someone else owns, `warnings` holds the sentence "Owned by <owner>, not you: this apply changes their agent and the owner stays <owner>."

- `action` is `created`, `updated`, or `unchanged`. A definition with the same digest as the current version is `unchanged` and writes nothing. A new version records its git source in the stamp and its commit as the version notes.
- `changes` are classed `content` (skills, named with their scope: `+ skill ibmi (builtin) v1`), `surface` (tools, parameters, `confirm`, toolsets, the source of each tool, toolkits, the scope each resolved to, and their filters: `toolkit github (personal: alice) → (instance)`), or `authority` (sources, `requires`).
- `toolkits` lists each toolkit of the definition that runs (diff: the would-be one) as `{name, scope, owner, host, builtin}`: every call through it sends data to `host`, outside the instance. `owner` is the person for a personal toolkit, `null` otherwise.
- `skills` lists each skill the same way, as `{name, scope, owner, version}`.
- `findings` check each `ibmi` source's user profile against its `requires` (on the first apply and when `requires` changed) and carry the grant that fixes a gap. `checks` compare each tool's SQL (parsed with `QSYS2.PARSE_STATEMENT`) with its source's `requires`. A statement whose parse result is over 128 KiB, which is about 45 objects (each table, view and routine, and each use of a function, counts as one), is not checked; its note says so, and the apply is not affected. All 176 curated tool statements name 313 objects together, and at most 7 each. A diff runs its check queries 8 at a time. A tool or table lookup that waits more than 30 s for its turn is not checked, with one note for its profile (`not checked: timed out ...`). One run of the checks (a diff or apply) checks at most 2,000 declared requirements, tools and objects together: first what each profile declares, in profile and list order; then the free-form tools; then the other tools, in tool-name order, each counting the objects its statement names, and at least one. The authority checks (`findings`) check at most 2,000 requirements of their own. Past either cap the rest are not checked, with one note per profile that says how many of its tools and declared requirements were left, and none of that profile's declarations is reported as unused. A person's diffs and applies run their checks two at a time, and each keeps its place until its response has been read; a third goes ahead unchecked, with a note (`not checked: 2 other diffs or applies of yours are running their checks ...`). Requests over 4 MiB are refused by the API's body limit (N6). A manifest at the real limits fits: its bundle files hold 1 MiB in all, which JSON escaping makes about twice as long for ordinary text (at most three times for printable text a client escapes to ASCII; a control character takes six bytes), and skills are not in the request (the CLI pushes them to the skill store first, and the manifest names them). So what one person's checks can hold is 2 × (2,000 declared requirements, tools or objects × about 4.5 KiB each with short names, up to about 11 KiB with names and requirement strings at their 1,024-character [limits](#limits), each with its row, table names, reference and part of the response, + 2,000 authority requirements × about 340 bytes) + 2 × 8 × 128 KiB of replies being read: about 21 MiB, and up to about 45 MiB at the string limits. Reading and compiling a request comes on top, and each request pays for its own: about 35 MiB for a 4 MiB manifest at the [limits](#limits), and up to about 100 MiB to read and refuse any 4 MiB body (N6's residual). Measured through the route: one diff at the cap, 9 MiB; with 37 tools of 1,020-character names, a 4.8 MiB response in 12.5 MiB (16 MiB with every object in its own schema); with 2,000 declared objects of 1,020-character names, a 4.3 MiB response in 22 MiB; two diffs at the cap and one 4 MiB diff at the limits at once, 38 MiB. Many people's checks add up with the number of people. `suggested_requires` and `references` say what each source's tools use. All four are warnings only; diff returns them for an unchanged definition too.

Refusals:

| Status | Error | When |
|---|---|---|
| 400 | `manifest_invalid` | The bundle is invalid; the message names the path |
| 403 | `not_agent_owner` | The agent exists and you are neither its owner nor an admin, even when nothing changed |
| 409 | `version_conflict` | `expected_version` is not current; the body carries `current_version` |
| 409 | `agent_id_taken` | The id belongs to a code-defined agent or team, a live stored agent no manifest defines, or a stored team or workflow, archived or not; the sentence says which |
| 409 | `agent_archived` | The id belongs to an archived agent you can see: yours, one with no owner, or (for an admin) anyone's |
| 409 | `agent_id_taken` (`'<id>' is not available`) | The id belongs to another member's draft or archived component, which you cannot see |

A team of applied agents has its own manifest (`kind: Team`), applied through `POST /teams:apply` and `POST /teams:diff`, which work the same way and pin each member's version: see [Teams](teams.md#team-manifests). An agent apply refuses an id that a team holds, with `409 agent_id_taken`.

## Ownership, versions, and wiring

The first apply makes the caller the agent's **owner** (agno's `components.user_id`: the person, or `sa:<name>` for a service account). Only the owner or an admin can apply to it, roll it back, set its model, or delete (archive) it; anyone else gets 403 `not_agent_owner`. Only the owner or an admin can restore it. Apply writes published versions, so every member can see and run the agent. These routes read the agent as agno's do: a draft is its owner's, and anyone else gets 404 `agent_not_found` for it. `GET /agents/{id}/versions` lists a published agent's draft versions only to its owner and admins; other callers see its published versions.

| Action | Route | CLI |
|---|---|---|
| List versions with stage, git source and model preferences (`model`, `reasoning_model`, `followup_model`) | `GET /agents/{id}/versions` | `ixora agents versions <id>` |
| Make a published version current | `POST /agents/{id}/versions/{version}/current` | `ixora agents rollback <id> <version>` |
| Set or clear the default model | `PUT /agents/{id}/model` (`{"model": null}` clears) | `ixora agents set-model <id> <provider:model-id>` or `--clear` |
| Pick a model for one run | `model` form field on the run | `ixora agents run <id> '<message>' --model <provider:model-id>` |
| Archive (agents only; a team or workflow id is 404 `agent_not_found`, archive it with `DELETE /components/{id}`. A live team that pins the agent blocks it with 409; for a member only their own teams count, as on agno's route) | `DELETE /agents/{id}` | `ixora agents delete <id>` |

- Rollback answers 409 `agent_needs_conversion` for a version applied as `ixora/v2`, and 400 `invalid_version` for a version that is not published or that pins an archived member, and 404 `agent_not_found` or `version_not_found`.
- The model override and the approval mode are instance wiring. They persist across applies and restarts.
- Delete archives the agent, disables its schedules, and forgets its model override and its approval mode. The id stays reserved. `ixora components restore <id>` brings the agent back. Its schedules stay disabled until you resume each one with `ixora schedules resume <id>` (after `ixora features enable schedules`). Apply its manifest again after a restore, and set the model and approval mode again if it had its own (until then it uses the instance defaults). A delete is refused with 409 while a live team still includes the agent.
- agno's routes that edit a definition directly (`PATCH /components/{id}`, `POST /components/{id}/configs`, `PATCH /components/{id}/configs/{version}`) answer 409 `definition_managed` for a manifest agent. agno's own rollback, `POST /components/{id}/configs/{version}/set-current`, answers the same for an `ixora/v3` agent, because only `ixora agents rollback` checks its sources and restarts its Toolbox process.
- No stored agent or team carries `filesystem`, `offload_tool_results` or `save_response_to_file`. A stored `filesystem` or `save_response_to_file` names files on the API host or in any database schema. A stored `offload_tool_results` would offload every tool of any stored agent; a manifest's `offload` turns offloading on instead ([Result offloading](#result-offloading)). `POST /components` and the routes above answer 400 `config_refused` for a body or config that sets one. A row stored earlier loads without them, and the API logs a warning naming the component.
- A stored `learning` is `true`, `false`, or a learning machine of the instance (`{"name": "ixora"}`). An inline learning config answers 400 `config_refused`: agno would import each store's `schema` by the path it names. A row stored earlier loads without it.
- A stored tool dict's `requires_confirmation`, `external_execution` and `approval_type` have no effect: each tool pauses as the live toolkit's tool does ([registry.md](registry.md#tool-rehydration)).
- agno's `POST /components` answers 409 "This component is excluded from the registry" for an id agno reserves for its built-in managers (the list under [The manifest](#the-manifest)).
- A stored agent's or team's `model`, `reasoning_model` and `followup_model` (also `followups.model`) must be in the instance catalog (`GET /models`). `POST /components` and the routes above answer 400 `model_not_in_catalog` for a body or config that names another model. A row stored earlier with such a model does not load (422 on a run) until its model is changed or an admin adds it to the catalog.
- Every stored agent, team and workflow runs on the instance database. A `db` in a body or config may only name it (`{"id": "agentos-db"}`, or its full serialized form): one with its own `db_url`, `db_file`, `type`, schema, id or table names answers 400 `config_refused`. agno would otherwise open that database and store the component's sessions and runs there, unmasked. A row stored earlier runs on the instance database whatever its `db` names, and the API logs a warning.

## Database sources (`ixora/v3`, prototype)

An `ixora/v3` manifest carries its own database connections under `sources`, in MCP Toolbox for Databases' YAML schema, and its tools under `tools`, keyed by name. A source of `type: ibmi` runs natively over Mapepire on a managed connection; every other type runs in a Toolbox child process that the API starts for the agent on first use and stops when it is idle. `ixora agents apply` creates, updates and removes the connections of the agent's inline sources, so an agent whose sources are all inline needs no `connections add`. A source that names a stored connection (`connection: <name>`, or `--connection <source>=<name>` at apply) needs that connection first. The schema is [`agent-manifest.v3.schema.json`](schemas/agent-manifest.v3.schema.json), and [the Ixora cookbook](https://github.com/ixora-ai/cookbook) holds six complete agents and a team.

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

A `type: sqlite` source is for admins only, because a SQLite file has no login: the API process's own files are its boundary, and `ATTACH` (through `execute_sql` or a tool statement) can create and write any file that process can write, whatever `access` says. A source of a type that signs in as the instance's own cloud identity is for admins only as well, because its Toolbox driver uses the instance's Google Application Default Credentials whatever login the document names. These types are listed in `CLOUD_IDENTITY_TYPES` in `toolbox/render.py`: `bigquery`, `spanner`, `firestore`, `bigtable`, `dataplex`, the `cloud-sql-*` and `alloydb-*` types, `looker` and the other Google types. A `redis` or `valkey` source with `useGCPIAM` set to anything but `false` is for admins only too, because its driver then sends a Google access token from those credentials as the password to the address the document names (`CLOUD_IDENTITY_FIELDS`). A personal or agent-owned connection of either kind runs only while its owner is an admin: when the owner is made a member, the agent's Toolbox process no longer starts on it, and a process that is already running refuses its next tool call within five seconds. A member's database source must name a single host name or IP address that resolves. Its `host`, and the host of a URL field (`uri`, `url`, `baseUrl`, `base_url`, `apiEndpoint`) or an address field (`address`, `addresses`), is resolved when the manifest is applied, and the apply is refused when any address is loopback, unspecified or link-local, or belongs to one of the stack's own services (such as `agentos-db`), to the API's own container, or to the container host's gateway. The gateway is the default route of the API's container and the address of the names Docker and Podman give the host (`host.docker.internal`, `host.containers.internal`, `gateway.docker.internal`), because the host publishes this instance's own ports. So a member cannot reach a database that runs on the Docker or Podman host; an admin's personal source can. A list of hosts, a port inside `host`, a `queryParams` key that names another host (`host`, `hostaddr`, `service`, `servicefile`), and Oracle's `tnsAlias`, `tnsAdmin` and `walletLocation` fields are refused as well. These checks run whenever a connection's document is stored, an update that changes only its values included, because a value can be the host. Two cases are not checked: the child resolves the host again when it connects, so DNS that answers differently by then is not caught, and DSN or descriptor fields such as Oracle's `connectionString` are not parsed. A source's top-level `password` must be a `${NAME}` reference, and the apply is refused when it is literal text. Any other credential written as literal text (another password, secret, key, token, cookie or auth field, any value under `headers`, or a URL's password) is stored as written and draws an apply warning that asks for a `${NAME}` reference, so that the vault holds it. The literal reads `***` in `GET /agents/{id}/sources` and, for anyone but the owner and admins, in agno's `GET /components/{id}/configs` routes. The instance keeps each `${NAME}` value in its vault and reuses a kept value only for a source whose document, values and pin are unchanged, so an apply that moves a source must send its values again. An apply restarts the agent's Toolbox child only when the configuration or the values it loads changed.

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
| 403 | `source_admin_only` | A member declared a source that signs in as the instance's own cloud identity: one of the `CLOUD_IDENTITY_TYPES`, or `redis` or `valkey` with `useGCPIAM` |
| 400 | `source_host_refused` | A member's source host is not a single host, does not resolve, or resolves to a loopback or local address, to the stack's own services or to the container host's gateway; or its `queryParams` name another host; or it sets Oracle's `tnsAlias`, `tnsAdmin` or `walletLocation` |
| 400 | `source_pin_required` | A new ibmi source came without a certificate pin |
| 409 | `connection_managed` | A connections command on a connection a manifest manages |
| 409 | `sources_changed` | A rollback to a version whose sources differ. A run that would load an agent at a version whose Toolbox sources or tools differ from the current ones: a run pinned with `version` (read as agno reads it, so `" 1"` and `"1.0"` are version 1), a continued run that started pinned (agno continues it on that version), or a run of a stored team or workflow whose link pins such a version of a member or step, or a version whose tools of any kind differ from the current ones. Save the team or workflow again to pin the current version |
| 404 | `tool_not_found` / `type_not_found` | A call of a tool the agent's Toolbox sources do not run; a type with no prebuilt tools |
| 422 | `toolbox_rejected` | Toolbox refused the configuration at apply: a bad field, an unreachable database or a refused login (secret values masked) |
| 422 | `tool_error` | A direct tool call failed, for example a write the database refused |
| 501 | `toolbox_not_installed` | The image has no Toolbox binary (ppc64le) |
| 502 | `toolbox_unavailable` | The agent's Toolbox child cannot start; a run or continued run of the agent, or of a stored team or workflow with such a member or step, is refused before it streams |

Delete archives the agent and removes its sources, secrets, managed connections and child. After `ixora components restore <id>`, apply the manifest again to recreate them. Removing a user also removes the sources of another user's agent that use a secret or a managed connection the removed user owns (an admin who applied a member's agent owns them), and keeps that agent's other sources; the removal lists those agents in `sources_forgotten`, and each needs an apply with its secrets again.

## SQL tool YAML

Tools use the sql-tools-config format, validated against `tools/sql-tools-config.schema.json`. The API runs them in-process over Mapepire, on the connection of the tool's `ibmi` source.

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
```

- `enabled: false` hides a tool.
- Parameters are bound as `?` markers, never as literal SQL text. `enum`, `min`/`max`, `minLength`/`maxLength`, `pattern`, and `itemType` are checked before the statement runs. An `array` parameter expands to `IN (?, ?, ...)`.
- `sensitive: true` on a parameter marks its value as a secret (a password or a key, at most 1,024 characters): once the tool runs, the value is masked as `********` in the logs, and in the stored run rows of the run that passed it, however the run ends: except a run with no user (an eval, an unowned schedule), and a run continued after a restart or after the bounds dropped its values ([architecture.md](architecture.md#redaction)). Its spans are masked on a best-effort basis; architecture.md lists the spans that can still hold it. The session row and other runs keep it as typed. A confirmation-gated call's arguments are stored unmasked while it waits for the user.
- `confirm: true` makes it a write tool (`run_write_tool` only). A tool whose statement is not one SELECT, WITH or VALUES, a CALL included, must be one: `run_tool` refuses it on every connection, and `apply` warns about it.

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

An agent it creates has no `sources:`, so its IBM i tools are refused (`agent_needs_conversion`) until it is rewritten as an `ixora/v3` manifest and applied. Its model cannot be overridden (`PUT /agents/{id}/model` answers 409 `model_not_overridable`).
