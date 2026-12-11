# Upgrade to agno 3.3

Ixora moves from agno 3.2.1 to agno 3.3.0. This note is for anyone who runs an instance on a release built on agno 3.2. The first boot of the new image migrates the database, and the migration cannot be reverted. A Company Product is now a Goal, in the API, the scopes, the tools and the CLI.

## Before you upgrade

- **Back up the database.** There is no rollback. An image on agno 3.2 that starts on a migrated database shows an empty Company. To go back, restore the backup. With the release compose file:

  ```bash
  docker compose exec -T db pg_dump -U ai -d ai -Fc > ixora-pre-agno-3.3.dump
  ```

  Replace `ai` with your `DB_USER` and `DB_DATABASE` if you changed them. With Podman, use `podman compose`.
- **Stop every API process on the old image first.** Do not run the old and the new image against one database, not even during a rolling deploy. The migration renames each table with a 10 second lock timeout, so an old process with an open transaction makes the boot fail. An old process that starts after the rename writes Company records into new, empty tables that the new image never reads.
- **Install the CLI release that ships with this upgrade.** An older CLI calls `/company/products`, which is gone.

## What changed

### A Product is now a Goal

There is no alias for the old names.

| Was | Is now |
|---|---|
| `/company/products` routes | `/company/goals` |
| Fields `product_id`, `purpose` | `goal_id`, `objective` |
| Tables `ai.agno_company_products`, `ai.agno_company_products_details` | `ai.agno_company_goals`, `ai.agno_company_goals_details` |
| Agent tools `list_company_products`, `get_company_product` | `list_company_goals`, `get_company_goal` |
| Company file folder `products/<id>/` | `goals/<id>/` |
| CLI `ixora company products`, `--product` | `ixora company goals`, `--goal` |

A Project or a Task no longer needs a Goal. A Task that names no Project goes into the Default Project.

The migration rewrites the old tool names in the instructions of each stored Routine. It does not change text that a person wrote elsewhere: the message of a plain schedule, and the instructions in an agent manifest. If one names `list_company_products` or `get_company_product`, edit it.

### Scopes

`products:read`, `products:write` and `products:delete` are now `goals:read`, `goals:write` and `goals:delete`.

- The `member` role is updated at boot.
- A custom role that holds a `products` scope keeps the same access. agno reads the stored scope as the `goals` scope.
- A role write accepts only the new names. `ixora roles create` or `ixora roles edit` with a `products` scope answers `400 invalid_scope`.

### Built-in components need their own scopes

A scope for a whole type, such as `agents:run` or `teams:run`, no longer reaches agno's built-in components. Each one needs its own scope:

| Component | Scopes |
|---|---|
| Ixora Assistant | `teams:superagent:read`, `teams:superagent:run` |
| Platform Builder | `agents:platform-builder:read`, `agents:platform-builder:run` |
| Mini Agent | `agents:miniagent:read`, `agents:miniagent:run` |

- The `member` role gets the six scopes at boot (template version 4). Each is added only while the role holds the scope for the whole type: if an admin removed `teams:run` from `member`, the boot does not add `teams:superagent:run`.
- A custom role is not changed. Until an admin adds the scopes, its members cannot chat with Ixora Assistant, and their Routines and Tasks on Mini Agent are refused with `403`.
- A service account holds only what both its own role and its owner's role hold. It reaches a built-in component only when both roles hold the scope.

The boot logs a warning for each role that holds the type-wide scope without the built-in scopes. The warning ends with the command that adds them, for example:

```bash
ixora roles edit ops --add agents:miniagent:read --add agents:miniagent:run --add teams:superagent:read --add teams:superagent:run
```

The change applies on the next request. Leave a role as it is to keep its members away from these components; the warning repeats at each boot.

### Routine auto-accept is off by default

agno 3.3 turns automatic acceptance on for a new Routine that does not set it. Ixora keeps it off. A new Routine accepts none of its own Tasks unless the request sets `auto_accept`: on `POST /company/routines`, on `POST /company/setup`, or when a person asks Ixora Assistant to turn it on. Routines that exist before the upgrade keep their setting.

### Ixora Assistant

- **Finished-work reports.** When a Task run or a background run that Ixora Assistant started ends, AgentOS starts a run of Ixora Assistant in the person's conversation that reports the result. A report is sent only when Ixora Assistant's model is one of the classes agno lists in `agno.os.manager.linked_work._DELIVERED_TO`: Claude (Anthropic, AWS, Azure, Vertex AI), Gemini, OpenAI (`OpenAIChat`, `OpenAIResponses`), Azure OpenAI and xAI, the last three only on the provider's own endpoint; any other provider, such as an OpenAI-compatible endpoint (`OpenAILike`), gets no report.
- **Background runs.** Ixora Assistant can start an agent, team or workflow run in the background. Such a run uses the agent's bindings only, as a schedule does. It never uses the person's default connection, so an agent with an unbound profile slot is refused with `409 bindings_required`. A background run that pauses for a confirmation is approved in the chat with `continue_paused_run`. The tool hands the answer to the run's queue ticket and returns `status` `PENDING`; agno's worker continues the run with the person's authority. Outside the chat, the person continues it with `ixora agents continue <agent_id> <run_id> --confirm --session-id <session_id>` or `ixora teams continue <team_id> <run_id> --session-id <session_id> --requirements <json>`. The CLI continues a queued run in the background on its own.
- **Schedule tools.** Ixora Assistant pauses, resumes and deletes schedules from the chat. A person changes their own schedules and pauses and resumes their own Routines. Deleting a Routine needs an admin. A delete asks for confirmation. Each call, allowed or refused, is recorded in the decision log with the person as the actor and the route it stands for as the target, marked `[Ixora Assistant]` (`app/assistant_decisions.py`).
- **Tool-call limit.** A run of Ixora Assistant can make 96 tool calls, up from 24 (agno's default).

### Schedules

- An admin can pause, resume and delete any schedule on the `/schedules` routes, a member's Routine included, and pause and resume Company automation.
- A schedule or Routine that targets a built-in component fires only when it was saved with its owner's authority. Schedules saved under token sign-in carry it. One saved without it answers `403 Insufficient permissions for scheduled target` at each firing: save it again.

### Agent manifests

- **`search_chat_history`.** A manifest sets it under `options`, as it sets `read_chat_history`: `options: { search_chat_history: true }`. The agent gets a `search_chat_history` tool that finds literal text in the earlier turns of the current session. It reads only that session, never the person's other sessions or another person's. `ixora agents inspect` shows it in the history section. See [agent-builder.md](../agent-builder.md).
- **`compaction`.** agno 3.3 adds `compaction` to Team. Teams have no manifest, and the built-in team is unchanged. On an agent, `options.compaction` is stored but has no effect: agno does not restore `compaction` when it loads a stored agent or team.

### Other

- **Task context.** A Task carries context entries (`POST /company/tasks/{id}/context`, `DELETE /company/tasks/{id}/context/{entry_id}`). Only the Task's owner or an admin attaches or removes one.
- **Task input.** A Task's executor receives the brief, the evidence and the attached context. It no longer receives the company wiki or the Goal's pages. An IBM i agent has no tool that reads them, so attach the pages it needs as context.
- **Archived Goals.** Archiving a Goal archives its Routines, whoever owns them. Restoring the Goal brings them back: a scheduled Routine comes back paused, and its owner, or an admin, resumes it.
- **`/filesystem`.** Every `/filesystem` route is still refused for every caller with `403 filesystem_disabled`. The message is now "agno's filesystem routes are not enabled on this instance."
- **`GET /config`.** The answer has an `authorization` block and feature flags. Every caller with `config:read` reads the basic fields; only an admin reads the role and audit settings.
- **Team sessions.** `POST /teams/{id}/sessions/{session_id}/compact` needs `teams:run`.
- **Model providers.** `sarvam` is accepted as a custom provider.

## Upgrade

1. Back up the database and stop the old API ([Before you upgrade](#before-you-upgrade)).
2. Replace `compose.yaml` with the new release's copy, then start the instance:

   ```bash
   docker compose pull && docker compose up -d
   ```

3. Wait for the API to report healthy. The first boot holds the boot lock while it:
   1. renames the Company tables and columns, and creates the tables that are new;
   2. rewrites the stored Routine schedules;
   3. moves the Company files into one `company` namespace in `fs.agno_fs`;
   4. adds the built-in component scopes to the `member` role and resyncs the service accounts.
4. Read the API log for warnings ([Checks after the upgrade](#checks-after-the-upgrade)).

An error in the migration stops the boot, and the API serves nothing. The error text names the table or file in conflict. Fix the cause and start the API again: each table type migrates in its own transaction, and an unfinished one runs again. Details: [architecture.md → The agno 3.3 Company migration](../architecture.md#the-agno-33-company-migration).

## Company files the migration could not place

agno cannot place the files of a Goal or a Task in two cases: two ids differ only by letter case or a slash, or the record no longer exists. It leaves those files where they were, and the boot still completes.

**How you see it.**

- The API log has one warning at boot. It names each namespace, its file paths, and the Goal or Task ids that could own it.
- A request for an affected Goal or Task folder answers `500` with `error_id` `migration_required_error`. The response does not carry the instruction; the server log does.

**Read the report.** Run this in the API container:

```bash
docker compose exec api python -c "from agno.db.migrations.versions.v3_3_0 import company_files_left; from db import get_postgres_db; print(company_files_left(get_postgres_db()))"
```

It prints one entry for each namespace: `namespace`, `paths` and `owners`. An empty list means that nothing is left. `owners` holds several ids when agno 3.2 kept their files in one namespace, and is empty when no record has the id.

**Resolve it.** Decide which Goal or Task owns each namespace, then move it:

```bash
docker compose exec api python -c "from agno.db.migrations.versions.v3_3_0 import move_company_files; from db import get_postgres_db; move_company_files(get_postgres_db(), owners={'<namespace>': '<goal or task id>'})"
```

Run the report again to confirm that the list is empty.

## Checks after the upgrade

1. **Goals.** `ixora company goals list` shows the records that were Products.
2. **Roles.** `ixora roles list` shows the same roles as before. `member` holds the `goals` scopes and the six built-in component scopes.
3. **Log.** The API log has no migration error. Act on each `Role <name> reads or runs every agent or team but not agno's built-in ones` warning, and on a Company files warning if there is one.
4. **Ixora Assistant.** A member can chat with Ixora Assistant.
5. **Routines.** A Routine that ran before the upgrade fires at its next time and its run completes.
