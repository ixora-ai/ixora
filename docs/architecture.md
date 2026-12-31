# System architecture

## Services

| Service | Port | Runs | Purpose |
|---|---|---|---|
| `agentos-db` | 5432 | Postgres + pgvector | Sessions, memory, embeddings, and the `ixora` schema (principals, vault, connections, agent sources) |
| `agentos-api` | 8000 | `uvicorn app.main:app` | FastAPI/AgentOS backend. Runs every IBM i tool call in-process over Mapepire, and runs MCP Toolbox child processes for the other source types |
| `carbon-ui` | 3000 | Next.js 16 | Chat UI |

The API reaches an IBM i directly over the Mapepire WebSocket protocol (port 8076 by default). Every other source type (Postgres, MySQL, SQLite and the other MCP Toolbox for Databases types) runs in a Toolbox child process that the API starts for an agent on first use and stops when it is idle ([toolbox/README.md](../toolbox/README.md)). There is no MCP container. The `rag` compose profile adds OpenSearch and a retrieval API; see [docker-guide.md](docker-guide.md).

## IBM i execution

`MapepireBackend` (`agents/tools/ibmi/backends/mapepire.py`) is the only execution backend. The wire client is in `mapepire/` (`connection.py`, `protocol.py`, `pool.py`).

Each tool call runs on a stored connection, chosen by `runtime.resolve.resolve_target`:

1. The tool's source comes from the stored agent definition, never from the run form.
2. The source runs on the connection a person named for this run (`ixora agents run --connection <source>=<name>`, only when the manifest sets `allow_override: true`), else on the connection the apply stored for it (`ixora.agent_sources`). The call runs at the narrower of the source's access and the connection's.
3. A code-defined agent or team has no source, and neither has a stored one that no manifest defines. When one of them has IBM i tools, its IBM i calls are refused, and the run guard refuses its runs up front with 409 `agent_needs_conversion`. A code-defined team counts as having IBM i tools when its own tools or those of any member include `IBMiToolkit`. agno serves only the deployment's top-level code agents and teams ahead of a stored component with the same id, so the run guard and `GET /agents/{id}/runtime` judge those code components. A stored component that shares its id with a code team member or a workflow step is what agno serves, so they judge the stored component instead.
4. A source whose connection was removed and a connection whose owner is disabled are refused with `RUNTIME_CONNECTION_UNAVAILABLE`.

The connection's password comes from the vault. Every job checks the connection's pinned TLS certificate before it sends the password. The client fails closed: a TLS server with no pin and no CA is refused before anything is sent (`ignore_unauthorized=True` exists for tests only). The pool identity's credential digest is keyed per process (HMAC), and logs print only `user@host:port`. Full rules: [agent-runtime/README.md](agent-runtime/README.md).

- **Pools.** One lazy pool per connection and credential version, keyed `conn:<id>:v<n>`. A password, pin or JDBC-option change opens a new pool. Each pool holds at most `MAPEPIRE_POOL_MAX_SIZE` jobs. A background sweeper closes jobs idle longer than `MAPEPIRE_POOL_IDLE_TIMEOUT_SECONDS` and keeps `MAPEPIRE_POOL_MIN_IDLE` open. The process keeps at most `MAPEPIRE_MAX_POOLS` pools and evicts the least-recently-used idle one. The lifespan in `app/factory.py` starts the sweeper and drains every pool on shutdown.
- **Checkout.** A call takes the most recently released idle job. With none idle, it starts opening a job in the background and takes whichever is free first: that job or one another call releases. A call that fails or is cancelled discards its job, which is closed in the background.
- **Sign-ons.** Every sign-on the IBM i rejects counts toward the profile's `QMAXSIGN`. Until a pool's first sign-on succeeds, the pool signs on one job at a time, and calls queued behind a failed sign-on share its error. After a rejected sign-on the pool does not sign on again for 5 minutes and answers `RUNTIME_MAPEPIRE_AUTH_FAILED` at once. A password change (`ixora connections update`) opens a new pool immediately.
- **Single worker.** Pools live in process memory, so the API runs one uvicorn worker.
- **Deadline.** `MCP_TOOL_TIMEOUT_SECONDS` (default 30) is the per-request Mapepire deadline.
- **Read-only floor.** Each connection's JDBC options (default `access=read call`) apply to its jobs, so the JDBC driver refuses writes (SQLSTATE 42505). Options are stored and shown in plain text, so an option that carries a credential (`user`, any `…password` such as `key ring password`, `additional authentication factor`) is refused.
- **Statement gate.** `require_read_only_sql` (`agents/tools/ibmi/preflight.py`) checks `validate_and_run_sql` and bound YAML statements. It allows one statement of at most 10,000 characters, starting with SELECT, WITH or VALUES (plus CALL on a `read call` connection), with no `FINAL`/`NEW`/`OLD TABLE (...)` data-change reference. A connection with `access=all` opens writes and turns this gate off for `validate_and_run_sql` and `run_write_tool`. `run_tool`, which pauses for no one, always runs only one SELECT, WITH or VALUES statement, whatever the access. Under the approval mode `confirm`, a person confirms each call; under `bypass`, no one does ([agents.md](agents.md#approval-mode)).
- **Write tools.** YAML tools marked `readOnly: false` run only through the confirmation-gated `run_write_tool`.
- **Row cap.** `IBMI_MAX_ROWS` (default 1000) truncates ad-hoc SQL and YAML tool results and sets `meta.truncated`. A result too large to hold (about 64 MiB once parsed) is refused with `RUNTIME_RESULT_TOO_LARGE` instead ([auth/connections.md](auth/connections.md)).

## Model configuration

Each agent's model is resolved when it loads. The order, the variables, and OpenAI-compatible endpoints are in [config.md](config.md#model-selection).

Keys, the model list and the default model change without a restart:

- **Catalog.** `GET /models` returns the environment entries (the defaults and `IXORA_MODELS`) followed by the rows of `ixora.model_catalog`, which admins add with `POST /models`. It is read on every check, with no cache (`runtime/models.py`).
- **Default model.** `PUT /models/default` stores a catalog model in `ixora.runtime_settings`; it wins over `IXORA_AGENT_MODEL`. `get_model` marks each model it builds from the default, and a change swaps the marked models on code-defined agents, team members and leaders, and Ixora Assistant (the team `superagent`), Platform Builder, Mini Agent and Company config (`runtime.models.follow_default`), and updates the learning machine and the web-context provider in place. The writing process applies it at once; the others read a snapshot at most 5 s old and poll every 5 s from the lifespan ([config.md](config.md#default-model)).
- **Providers.** `ixora.model_providers` holds the stored providers (`providers/`). Each key is a vault secret of kind `model.credential`, bound to the provider id, its name and the URL the key goes to. An environment provider (its variables set, or an `IXORA_ENDPOINTS` entry) wins over a stored row of the same name.
- **Build tagging.** `agents/base.py` builds a model without touching the database or the vault. A model on `anthropic`, `openai`, `google` or a custom provider (agno's class, for example `DeepSeek`) that no environment provider holds, and a model on any other valid prefix that agno does not know (an `OpenAILike` for an OpenAI-compatible provider), is tagged with its provider name. So is an embedder on `openai`, `google`, `openrouter` or a stored OpenAI-compatible provider (`agents.base.get_embedder`).
- **Getter refresh.** `providers/refresh.py` wraps agno's client getters (`Claude`, `OpenAIChat`, `OpenAIResponses`, `Gemini`, and the client properties of `OpenAIEmbedder`, which `OpenAILikeEmbedder` inherits, and `GeminiEmbedder`). A custom provider's class subclasses `OpenAIChat` or `OpenAIResponses` without its own getters, so the same wrappers serve it. On a tagged object, each call reads the provider's credential; when its `(id, version, name, URL)` changed, it sets the key and URL explicitly and drops the cached clients without closing them. An OpenAI model on OpenAI's own URL keeps `base_url` unset, because agno sends Ixora Assistant's linked work and finished-work reports to an OpenAI model only when `base_url` is unset. Every run path (agents, teams, A2A, MCP, memory managers, the learning stores, the web-context sub-agent) goes through a getter, so a new key applies on the next model call. OpenAI-compatible clients do not follow redirects.
- **Cache.** The providers service reads the rows at most once every 5 s per process, and reveals a key once per credential version. It holds one key per stored provider, as a `SecretStr` until a client is built, and drops it once the provider is gone (removed here, or missing from the next read of the rows). Another process on the same database sees a change within 5 s.
- **Missing provider.** A tagged model whose provider does not exist builds fine and fails its first call with `Model provider '<name>' is not configured on this instance`.

## Tool pipeline

```text
tools/*.yaml               SQL tool definitions (schema: tools/sql-tools-config.schema.json)
      │  uv run python parse_mcp_tools.py   (run by hand after an edit)
      ▼
tools/toolsets.json        compiled toolset registry
      │
      ▼
ixora_tools([...])         agents/utils/toolsets.py: returns one scoped IBMiToolkit
      │
      ▼
IBMiToolkit                agents/tools/ibmi/toolkit.py: preflight, scope, envelope
      │
      ▼
MapepireBackend            in-process, to the IBM i on port 8076
```

- Tool YAML defines toolsets by domain (for example `performance`, `job_management`). An agent is granted the toolsets it needs; the names set the toolkit's scope.
- YAML tools are not registered one by one. The agent reaches them through `list_toolsets`, `list_tools`, `describe_tool`, `run_tool` and `run_write_tool`. A run is refused until `describe_tool` has been called for that tool in the session.
- `enabled: false` hides a tool. Parameter constraints (`enum`, `min`/`max`, `minLength`/`maxLength`, `pattern`, `itemType`) are enforced before the statement is sent; arrays expand to `IN (?, ?, ?)`. A `sensitive: true` parameter's value is masked in the logs and in its run's stored rows once the tool runs, and in its spans on a best-effort basis ([Redaction](#redaction)).
- In an agent manifest, an `ibmi-sql` tool names the source it runs on (`source:`).
- Every agent also gets the toolkit's fixed surface: `validate_and_run_sql`, `validate_sql`, `run_cl`, `discover_services`, `list_schemas`, `list_tables`, `list_columns`, `list_related` and `describe`. `run_sql` exists but is not registered: the model's SQL entry point is the validated, confirmation-gated `validate_and_run_sql`.

Module map and error codes: [agents/tools/ibmi/README.md](../agents/tools/ibmi/README.md).

## Storage

Postgres + pgvector holds all persistent state:

- **Sessions** in `agno_sessions`, per agent.
- **Runs** in `agno_runs`, one row per run. agno 3.0 moved runs out of `agno_sessions.runs`. The old column stays as a backup until someone runs `PostgresDb.cleanup_legacy_runs_column()` by hand.
- **Memory and learning stores.** See [learning.md](learning.md).
- **Knowledge embeddings.** PgVector hybrid search. See [knowledge.md](knowledge.md).
- **The `ixora` schema** (`db/tables.py`): principals, sign-in keys, one-time codes, the shipped role templates applied (`role_templates`), each service account's role (`service_account_roles`), vault secrets and audit, connections, toolkits (external MCP servers, see [toolkits.md](toolkits.md)), agent sources (`agent_sources`), per-run connection overrides (`run_overrides`), agents and teams published as MCP tools (`mcp_tools`), agent wiring, model providers, the model catalog rows, and the schema's fingerprint (`schema_version`, see [below](#the-ixora-schema)).
- **Roles** in agno's role store, `ai.agno_authz_*`: each role's scopes, each person's role, agno's change trail of both, and its decision trail of each authenticated request (pruned past `IXORA_AUDIT_RETENTION_DAYS`; both trails are read by admins at `GET /authz/audit` and `/authz/decisions`). ixora writes them through `auth.roles.role_store()` ([auth/authentication.md → Roles](auth/authentication.md#roles)).
- **Platform skills** in `ixora_skills`. See [skills.md](skills.md).

The connection URL is built from `DB_*` (or `DATABASE_URL`) in `config/database.py`; the engine and sessions are in `db/`.

### Loading stored agents

agno builds a stored agent or team from its component rows on each request, one component at a time. For a list (`GET /agents`, `GET /teams`), `runtime/listing.py` first reads the rows of the whole page and of the teams' members in a few queries, and `db/listing.py` holds them for that one listing, in a context variable: agno's own code then builds each component from them. Nothing is kept after the listing, so an owner, a privacy setting or a version that changed is read again by the next request.

### Redaction

agno stores a run's input, messages, tool arguments and results, and each trace span (`AGNO_TRACING`, on by default) verbatim. One module, `vault/redact.py`, masks secrets as `********` in what the process logs and stores. It knows two kinds of secret:

- **Known values.** Every value the vault stores or reveals, the Basic-auth value of each revealed connection password, the environment's provider keys (`KEY_VARIABLES`, custom providers, `IXORA_ENDPOINTS` key variables), `DB_PASS`, `SLACK_TOKEN` and `PARALLEL_API_KEY`, and each value passed to a tool parameter marked `sensitive: true`. Values under 4 characters are not masked. A value with no letter or digit is not masked in the logs; a `sensitive: true` one still masks its own run's rows. A vault value is masked once its write commits; deleting or replacing it stops masking the old value. One person keeps at most 256 stored secrets (connection passwords and toolkit header values): a new one past that is refused with 409 `credential_unreadable` and a message that names the limit. Each person keeps their newest 256 `sensitive: true` values masked in the logs (a service account's count for its owner, in a request or in the durable queue; a queued run whose account was revoked or expired counts against one shared bucket), and the instance its newest 2,048 in all; a value the vault or the environment also registered stays masked.
- **Password syntax.** CL password keywords (`PASSWORD(…)`, `PWD(…)`, `CURPWD`, `NEWPWD`, `OLDPWD`, any `…PWD` or `…PASSWORD`, quoted or not), the positional password of `CRTUSRPRF` and `CHGUSRPRF`, SQL `SET ENCRYPTION PASSWORD`, every string literal in an `ENCRYPT_*` or `DECRYPT_*` call, and `PASSWORD => '…'` arguments such as `QSYS2.CHANGE_USER_PROFILE`'s. Special values (`*NONE`), CL variables (`&PW`) and host variables are kept.

Where it applies:

- **Sessions, runs and spans are never masked with a person's values.** A member reads their own rows back, and can reach rows they did not write (a session with no owner, a Task run), so a guess that came back masked would confirm another user's password. The main database is a `db.redacted.RedactingPostgresDb`; its write methods mask what agno stores with:
  - credential shapes and password syntax (`skills.secret_scan.redact`);
  - the instance's own values of 20 characters or more, which cannot be guessed: environment provider keys, `SLACK_TOKEN`, `PARALLEL_API_KEY`, model provider keys and instance secrets in the vault, and the header values of instance toolkits. `DB_PASS` is masked in logs only: no run carries it;
  - a `sensitive: true` value, in the stored run row and tool-result rows of the run that passed it, and of the team or workflow run around it, whatever ends the run: it completes, pauses and is continued, is cancelled or loses its client, fails, or runs in the background or the job queue. The run is its `user_id` and `run_id`, so no other user's row is masked with the value. A run with no user (an eval, an unowned schedule) masks it in the logs only; under `IXORA_AUTH=none` every run is the local admin's. The process holds the value in memory for at most 7 days without a new value, bounded per person (512 runs, oldest dropped first; 1 MiB, newest runs kept) and in total (4,096 runs, oldest dropped first; 16 MiB, newest runs kept): a run continued after a restart, after 7 days, or after its person has started 512 newer runs that pass a sensitive value (4,096 on the instance) stores its earlier values as typed. A service account's runs count against its owner; a queued run whose account was revoked or expired counts against one shared bucket.
  - spans, best effort: the tool's span and the later spans of its trace are masked. These spans can still hold the value: the model span that first carries the call's argument (when it is stored before the tool starts; spans are stored in batches about 200 ms apart), every model span of a run continued after an approval (agno traces each of its model calls on its own), and every span of a run that agno moves to a new trace (a run started inside another trace). The session row and other runs keep the value as typed.

  So a person's own IBM i password, toolkit header or Basic value that reaches their run is stored as typed unless it matches password syntax or a credential shape. A pending, running or paused run is stored unmasked, because the job queue and the confirmation step read it back to carry on; its final save masks it, as does a terminal write that carries only a status (the job queue's cancel of a paused run). A paused run cancelled without the job queue stays PAUSED (agno records only the intent), so it is stored as is. The model and the caller still see the unmasked text during the run.
- **Files are masked on write.** agno writes files (a file store in `fs.agno_fs`, the Company files, the Company and Goal wikis) through the database engine directly, so the database object above never sees them. Every member can read a shared store and the Company files, so `filesystems.masking`, installed at boot by `app.factory`, wraps agno's `FileSystem.write`, `awrite`, `append` and `aappend`, through which every text write passes (the file tools, `replace_lines`, `CompanyFiles` and its `/company` routes, `write_wiki`). It masks the text before agno stores it with what a session row is masked with: credential shapes and password syntax, and the instance's own long values; never a person's values. agno's size limits count the masked text, and `append` with `unique` compares masked lines. Content that is not text is stored as given. The boot stops if agno no longer has those methods.
- **Offloaded tool results are masked on write.** A manifest agent with `offload` ([agent-builder.md](agent-builder.md#result-offloading)) stores a large tool result as a file in `fs.agno_fs` and its index row in `ai.agno_tool_results`. agno writes the payload through `FileSystem.write` (or `awrite`), so `filesystems.masking` masks it as above. Before that, the store (`filesystems.offload.ManifestResultStore`) masks it as `RedactingPostgresDb` masks the index row (its preview), which adds the run's `sensitive: true` values known when the result is stored. When the run ends, `RedactingPostgresDb` masks the run's payloads and previews again with every value the run passed, so a value a later tool call passed is masked in a payload stored before it. The index row's identifiers (ids, namespace, path, tool name) are never masked, because agno finds the payload and checks its owner by them. Only a manifest's `offload` turns offloading on: a stored agent or team still cannot set agno's `offload_tool_results` or `filesystem` key ([agent-builder.md](agent-builder.md#the-manifest)). A manifest agent's `filesystem` setting compiles to `dependencies.filesystem` instead, and the load hook attaches file tools on the instance database only ([filesystems.md](filesystems.md)).
- **Learnings** (the learnings table and the learned-knowledge base) are shared across users. They are masked with `skills.secret_scan.redact` (credential shapes and password syntax) alone.
- **Logs** mask every known value and password syntax. A log-record factory masks every record's message, traceback and stack text, for every logger, `agno` included. `app.factory` also masks `extra` fields where it prints them, and sends uncaught exceptions (main thread, other threads, unraisable) through logging. The `websockets` logger stays at `WARNING`: at `DEBUG` it logs the Mapepire upgrade's `Authorization` header.

Redaction is a safety net, not a guarantee: a password in free text, with no syntax or credential shape around it, is stored as typed.

### Boot migration

`db/migrate.py:migrate_databases()` runs from `app/main.py` before the first `create_agent_os()`. AgentOS creates its tables on construction, and an agno 3.0 `PostgresDb` refuses to open a table still in the 2.x shape. It covers what agno does not:

1. agno's `MigrationManager` over the main database. Since agno 3.3 it also covers Company OS: it renames the Products tables to Goals (`ai.agno_company_goals_details`, `ai.agno_company_goals`), renames `product_id` to `goal_id` and `purpose` to `objective`, rewrites the stored Routine schedules, and moves the Company files into one `company` namespace in `fs.agno_fs` ([below](#the-agno-33-company-migration)).
2. The same manager, with `table_type="knowledge"`, over each knowledge base's `*_contents` database (`security_knowledge_contents`, `user_knowledge_contents`, `learned_knowledge_contents`). agno's `POST /databases/all/migrate` walks only the session databases, so it never reaches these.
3. A `user_id` column and index on each PgVector table (`security_knowledge`, `user_knowledge`, `learned_knowledge`). agno leaves vector tables to the operator.
4. agno's six authorization tables in the main database (`db/migrate.py:ensure_authz_tables()`): `ai.agno_authz_policy`, `_grouping`, `_roles`, `_users`, `_audit` and `_decisions`. agno creates them on first use, not with its other tables, and the `ixora` sync below writes to two of them. The same call runs first when instance secrets are exported (`vault/env.py`), because that export is the boot's first `ixora` sync; it runs before the boot lock, so it holds the `ixora` sync lock while it creates tables. It also creates `ai.agno_service_accounts`, which ixora's mint inserts into. agno's named-token table, `ai.agno_service_account_tokens`, comes from step 1, which finds the accounts table already made by the export.
5. agno 3.2's three metrics tables in the main database (`db/migrate.py:ensure_metrics_tables()`): `ai.agno_component_metrics`, `ai.agno_aggregate_metrics` and `ai.agno_metrics_refreshes`. AgentOS refreshes metrics into them at startup and every 60 seconds. No agno migration covers them; agno creates them in its lifespan, without a lock, so the boot creates them first, under the `ixora` sync lock.
6. agno's Company OS, durable queue and file-store tables (`db/migrate.py:ensure_company_tables()`): `ai.agno_company_goals_details`, `ai.agno_company_goals`, `_sources`, `_projects` and `_tasks`, the job queue `ai.agno_jobs`, the index of offloaded tool results `ai.agno_tool_results`, and `fs.agno_fs`, the files of the Company wiki, each Goal and each Task, each person's Ixora Assistant notes, the manifest agents' stores and their offloaded tool results, in a schema of its own (the database role must be able to create schema `fs`). It runs after step 1 and creates only what is missing: on a new database, all of them. agno creates them on first use, or the jobs table when the queue worker starts; the boot creates them under the `ixora` sync lock. It also adds agno 3.3.5's partial index on `ai.agno_company_goals_findings (goal_id)` to a Findings table an older agno created (`ensure_findings_index()`), which agno declares only on a new table.
7. ixora's own tables: `ixora_skills` (`skills/store.py:migrate_skills_table()`) and the `ixora` schema (`db/tables.py:ensure_ixora_tables()`), which syncs only when its definitions changed ([below](#the-ixora-schema)). Skills and toolkits from before scopes move to them ([skills.md](skills.md#storage), [toolkits.md](toolkits.md#storage)).

Migrated metadata tables are stamped in `ai.agno_schema_versions`, and steps 3 to 7 read the catalog first and run DDL only for what is missing, so the call runs no DDL on a migrated database. A failed migration stays unstamped and re-runs on the next boot. Exceptions stop the boot rather than serve 500s behind a green `/health`.

The full boot order is: export instance secrets → migrate → check the vault key file (then warn when there is no `openai` model provider, and about each stored component, live or archived, whose id agno reserves for its managers) → bring the shipped roles into agno's role store (`auth.roles.reconcile_templates`), resync role-bound service accounts, and register the bootstrap admin → seed `.skills/` into the skills store → build the app. `app.main` runs the middle four steps through `app/_boot.py`, under a Postgres advisory lock, so API containers that share one database boot one at a time.

#### The agno 3.3 Company migration

The first boot on agno 3.3 migrates a database that agno 3.2 wrote. It runs once and has no way back.

- Back up the database first. A 3.2 image on a migrated database finds no Company records: it creates empty Products tables, and 3.3 never reads them.
- Stop every API process that runs agno 3.2 before the first 3.3 boot. Each table is renamed with a 10 second lock timeout, so a 3.2 process with an open transaction makes the boot fail. A 3.2 process that starts after the rename writes into the empty Products tables.
- An error stops the boot, as for every other step. Fix the cause and start again: each table type migrates in its own transaction, and an unfinished one runs again.
- A stored component whose `db` block names `products_table` loads as it is. Ixora reads the block with the Goals table name when it decides which database the component uses (`runtime/agents.py:db_divergence`).
- `python -m db.migrate` does not run agno's migration. On a database that agno 3.2 wrote and 3.3 has not booted on, it fails with `MigrationRequiredError`. Boot the API once first.

agno cannot place the files of a Goal or Task when two ids differ only by letter case or a slash, or when the record is gone. It leaves them, and logs a warning at boot that names each namespace, its paths and the ids that could own it. A request for such a folder then answers `500` with `error_id` `migration_required_error`; the instruction is in the server log only. List them and give each namespace its owner in the API container:

```bash
python -c "from agno.db.migrations.versions.v3_3_0 import company_files_left; from db import get_postgres_db; print(company_files_left(get_postgres_db()))"
python -c "from agno.db.migrations.versions.v3_3_0 import move_company_files; from db import get_postgres_db; move_company_files(get_postgres_db(), owners={'<namespace>': '<goal or task id>'})"
```

agno 3.3 does not let a type-wide scope such as `agents:run` reach its built-in components (Ixora Assistant, Platform Builder, Mini Agent). The shipped `member` role names them in its template. A role that an admin wrote is not changed. The boot logs a warning for each role that holds the type-wide scope without the built-in's own, with the command that adds it, for example `ixora roles edit <role> --add teams:superagent:run`.

agno 3.2 reserves the ids of its built-in managers even with the managers off (`superagent`, `platform-builder`, `miniagent`, and the former `*-internal` ids): a stored component under one no longer loads, runs or lists. The boot warning names each one. Re-create it under another id and move its sessions, then remove the row for good: `DELETE /components/{id}` only archives it, and agno refuses to enable its managers while even an archived row holds the id. In the API container:

```bash
python -c "from db import get_postgres_db; get_postgres_db().delete_component('<id>', hard_delete=True)"
```

If boot fails with `ScheduleDuplicateNamesError`, agno 3.0 cannot build its per-owner unique schedule-name index over existing duplicates. Find them, fix them with `ixora schedules update` or `ixora schedules delete` (a gated command group: `ixora features enable schedules`), and restart:

```sql
SELECT name, count(*) FROM ai.agno_schedules GROUP BY name HAVING count(*) > 1;
```

#### The `ixora` schema

`ixora.schema_version` holds one row: the fingerprint of the last sync, when it ran, and the `IXORA_VERSION` that ran it. The fingerprint is a SHA-256 of the schema as `db/tables.py` defines it (the PostgreSQL DDL of every table, constraint and index) and of `SYNC_STEPS`, a number bumped by hand when an explicit step changes.

Every boot reads the stored fingerprint, first when instance secrets are exported and again in the migration:

- **Same fingerprint:** that one `SELECT` is all. No DDL runs and nothing is logged.
- **Different or missing** (a deploy that changed `db/tables.py`, or a database from before fingerprints): boot takes a Postgres advisory lock, reads the fingerprint again, and if it is still stale, syncs in one transaction and stores the new fingerprint. A second container booting at the same time waits for the lock, then finds the sync done. If the sync fails, the transaction rolls back, nothing is stored, and the boot stops with the error.

A sync logs one `INFO` line to stdout for the old and new fingerprint and one per change, whatever `LOG_LEVEL` says (`app/_startup.py`).

What a sync applies:

| Definition | Sync |
|---|---|
| Missing schema or table | Created, with its indexes and constraints |
| Missing column | `ADD COLUMN`; existing rows get the server default, or NULL |
| Missing index, unique constraint, or foreign key | Created |
| Check constraints | Every check on an existing `ixora` table is dropped and the defined ones are added. Postgres keeps its own rewrite of a check's SQL, so a changed check cannot be told from an unchanged one. |
| Explicit steps (`db/tables.py:_plan`) | `access_tokens` is dropped; toolkits move from the `shared` flag to scopes; `principals.role` moves into agno's role store (each principal but `local` gets `role:<role>` in `ai.agno_authz_grouping`, unless they already hold one, and one `user.assigned` row on agno's change trail with actor `migration`), then the column is dropped |

What needs an explicit step in `_plan`, with `SYNC_STEPS` bumped:

- Renaming a table, column, or index. The sync would add the new name and keep the old one.
- Changing a column's type, nullability, or default, or an existing index, unique constraint, or foreign key.
- A NOT NULL column without a server default, added to a table that has rows. The sync stops with an error naming the column. Give the column a server default, or backfill it in a step.
- Dropping a column or table, and moving data.

To run a sync by hand, use `python -m db.migrate` in the API container. It reads the app's database settings (`DB_*` or `DATABASE_URL`).

- `python -m db.migrate --check` prints the statements a sync would run and exits 1 if there are any, 0 if the schema is in sync. It creates nothing. While the stored fingerprint is current, check constraints are compared by name only.
- `python -m db.migrate` creates agno's authorization tables when they are missing, then syncs now, whatever fingerprint is stored, under the same lock, and stores the fingerprint.

```bash
docker compose exec agentos-api python -m db.migrate --check   # local dev stack
docker exec <api-container> python -m db.migrate --check       # or podman exec
railway ssh --service ixora -- python -m db.migrate --check
oc exec deploy/<api-deployment> -- python -m db.migrate --check
```

## Authentication

- **`IXORA_AUTH=token`** (default). People sign in with a password or a one-time code and receive a sign-in key (`ixp_…`). They exchange it at `POST /auth/token` for a 15-minute HS256 access JWT. Machines use agno service-account tokens (`agno_pat_…`), minted by a person and acting for that person on IBM i. agno's `Authorization` object verifies both, with signing keys derived from the vault keyring, and enforces agno's route scopes with user isolation on: on the token's scopes for an admin or a service account, and on the person's role, in agno's role store, for everyone else ([auth/authentication.md → Roles](auth/authentication.md#roles)).
- **`IXORA_AUTH=none`** (local development only: `RUNTIME_ENV=dev`, and requests from this machine only). Every request runs as the built-in admin `local`.

The first admin: run `python -m auth invite <name> --role admin` in the API container and redeem the code with `ixora instances add … --invite`. Alternatively, set `IXORA_ADMIN_TOKEN_SHA256` to the SHA-256 of a sign-in key you generate; the boot registers it for principal `admin`.

Middleware, outermost first:

```text
UnreachedRecorder → CORS → MCPRouting → TrailingSlash → agno RunAuthorization
  → agno AuthMiddleware → CallerMiddleware → KnowledgeUrlGuard → DefinitionGuard
  → RunGuard → GZip → routes
```

- `UnreachedRecorder` (`auth/decisions.py`) sits outside agno's auth and records the `401`s and `403`s agno answers for service-account tokens it verified and the scheduler.
- agno's `RunAuthorizationMiddleware` keeps streamed runs, background tasks and WebSockets inside the caller's authorization.
- agno's `AuthMiddleware` verifies the credential and checks agno's route scopes, read from `app.state.scope_mappings`.
- `CallerMiddleware` (`auth/caller.py`) resolves the ixora principal (the person; for a service account, its owner with `via="sa:<name>"`), checks the scopes of ixora's own routes (`auth/scopes.py`), refuses unmapped routes to non-admins, refuses writes to agno's `/authz` role API and agno's own `POST /service-accounts` (accounts hold a role and are minted at `POST /auth/service-accounts`), re-checks a scheduled run's owner, and writes each request's row of agno's decision trail (`auth/decisions.py`).
- CORS is always outside agno's middleware. `restore_cors` re-installs it outside `UnreachedRecorder` too when `CORS_ORIGINS=*`, or under `IXORA_AUTH=none`, where it allows only pages on this machine.
- `KnowledgeUrlGuard` (`knowledge/guard.py`) refuses a non-admin's knowledge URL ingestion (the `url` of `POST /knowledge/content`, and the stored URL `POST /knowledge/content/{id}/refresh` fetches) unless the URL is https and public (`400 knowledge_url_refused`), and sends what agno then fetches for a non-admin through agno's pinned public fetch (one page or file, no crawl, no redirect off the URL's origin, a parser as the only `reader_id`; no refresh of a URL row). It also refuses a non-admin's write of agno's reserved `_agno` metadata, where agno keeps a row's source (`400 knowledge_metadata_refused`), and a non-admin's refresh of a row whose source is a server path.

agno's audit trail is on in token mode: the change trail of role and assignment changes and the decision trail of each authenticated request, both in `ai.agno_authz_*` and readable by admins only (`ixora audit`). The decision trail is pruned past `IXORA_AUDIT_RETENTION_DAYS`. See [auth/README.md → Audit trail](../auth/README.md#audit-trail).

Database credentials are not part of authentication. A principal stores connections (`ixora connections add`: a typed source document, with its secrets in the vault and, for an IBM i, a pinned TLS certificate). An agent's manifest names the connection each of its sources runs on, or the apply maps one (`ixora agents apply <dir> --connection <source>=<name>`), and every caller and schedule runs on it. The run guard refuses a run or a schedule whose sources cannot run, before the agent loads (`409 source_connection_gone`, `409 connection_owner_disabled`): [auth/connections.md → Run guard](auth/connections.md#run-guard).

ixora's routes refuse with `{"detail": "<message>", "error_id": "<code>"}`. Full reference: [auth/README.md](../auth/README.md).

The full request lifecycle, from sign-in to the IBM i job, is in [docs/auth/README.md](auth/README.md); every route, scope and error id is in [docs/auth/reference.md](auth/reference.md).

### Calling the HTTP API

- **Base URL.** `http://localhost:8000` for the repo's compose stack. `http://localhost:18000` for the release compose file, unless `IXORA_API_PORT` changes it.
- **Credential.** Send `Authorization: Bearer <token>`, where the token is an access JWT or a service-account token (`agno_pat_…`). To get a JWT, `POST /auth/token` with `Authorization: Bearer <ixp_ sign-in key>`.
- **Schema.** `GET /openapi.json` (public), or `ixora docs`.
- **Body size.** Each route accepts a request body up to its allowance (`app/body_limit.py`), whether or not the caller is signed in. A larger body is refused with `413 request_too_large` before the API reads it, with or without `Content-Length`.

  | Route | Allowance |
  |---|---|
  | `POST /auth/login` | 16 KiB |
  | `POST /manifests:apply`, `POST /manifests:diff`, `POST /connections/{ref}/explore`, `POST /skills` | 4 MiB |
  | `POST /agents/{id}/runs`, `POST /teams/{id}/runs` (attachments), `POST /knowledge/content` (uploads) | 32 MiB |
  | Every other route | 1 MiB |

  The limit sits just inside CORS, so a browser can read the 413, and outside agno's auth.

  The limit bounds each request, not how many arrive at once. Parsing a body costs more memory than the body itself. Measured as the API process's peak resident memory for one request at its allowance (amplifying JSON for the JSON routes), it is about:
  - under 1 MiB for a 16 KiB login;
  - 80 to 106 MiB for a 1 MiB JSON body;
  - 116 to 135 MiB for a 4 MiB manifest;
  - 127 to 154 MiB for a 32 MiB run upload, because the run guard buffers the body before the route parses it.

  So about 25 maximum-size uploads at once fill a 4 GiB container.

```bash
curl -s -X POST http://localhost:8000/auth/token -H "Authorization: Bearer $IXP_KEY"
curl -s http://localhost:8000/agents -H "Authorization: Bearer $ACCESS_TOKEN"
```

### MCP server

The AgentOS app serves MCP over streamable HTTP at `/mcp` (`app/factory.py` builds the `MCPConfig`).

- **Tools.** 9: agno's eight built-ins (`default_tools=True`: `get_agentos_config`, `run_agent`, `run_team`, `run_workflow`, `continue_run`, `cancel_run`, `get_sessions`, `get_session_runs`) and `get_run`. `run_agent` and `run_team` are Ixora's own (`app/mcp_runs.py`), under agno's names.
- **`background`.** `run_agent` and `run_team` take `background`, `true` by default. The run goes on the durable queue, as a REST run with `background=true` does (in the API process when `IXORA_DURABLE_QUEUE` is off), and the call waits up to 20 seconds (`app/queued_runs.py:WAIT_SECONDS`). A run that stops by then returns its result. A longer one returns status `RUNNING` with its ids, and `get_run` waits for it 20 seconds at a time. `background=false` waits in the call until the run ends. `continue_run` has the same 20 second limit for an agent or team run; `run_workflow` waits to the end.
- **MCP Tasks.** A client that supports them (`io.modelcontextprotocol/tasks`, protocol 2026-07-28) gets a background run of an agent or a team as a task, and polls it with `tasks/get`. A task poll writes no decision row.
- **Approval prompts.** When an agent's or a team's run pauses during a call and the client can ask its user (MCP elicitation), agno sends the question to the client, with the tool name and its arguments, and continues the run with the answer. A team asks for its members' calls too, and the question names the member. agno cuts the arguments at 300 characters; Ixora removes the limit, so the client gets the whole statement (Claude Code folds a long one on screen). Any other pause, such as one that waits for an admin's approval, returns status `PAUSED` with its requirements for `continue_run`.
- **Published tools** (`app/mcp_tools/`). `ixora mcp tools add` serves one agent or team as a tool with its own name and description, stored in `ixora.mcp_tools`. The tool takes `message`, `background` and `session_id`, and runs what `run_agent` or `run_team` runs. A FastMCP provider reads the table on every `tools/list` and `tools/call`, so a change needs no restart, and a caller gets only the tools whose agent or team its scopes can run. The owner of the agent or team, or an admin, publishes it. Deleting the agent or team deletes its tool.
- **Built-in switch.** `ixora mcp tools builtin off` (admin) serves only the published tools, and `get_run`, `continue_run` and `cancel_run` for the runs of published agents and teams, to every client of the instance. A middleware hides and refuses the others on `/mcp` and on agno's HTTP tool runner (`/mcp/server/tools/{name}/run`), and the server sends other instructions. The switch is the `ixora.runtime_settings` row `mcp_builtin_tools`. It does not limit what a caller may do on the REST routes; its role does.
- **Name and instructions.** The server is named `ixora`. `MCP_INSTRUCTIONS` is sent in the initialize response. `GET /mcp/server-card` is public and shows the name (`title`); it never lists a published tool.
- **A run outlives its call.** When a client times out or disconnects during a run tool or `continue_run`, the run goes on to its end and is stored. Its tool calls still run, on the connections of the agents' sources, and a write that needs approval still pauses. The client reads the result with `get_run`, or finds the run with `get_session_runs`, and stops it with `cancel_run`; starting the work again runs it twice. A queued run whose API process stops ends with status `ERROR` when the queue finds its worker gone.
- **Auth.** The same bearer-token check as every route, on any `Host` header. In token mode no setting restricts hosts. Each tool checks the scope and ownership of the REST route it stands for.
- **Logs.** A tool call refused for a missing scope logs one WARNING line, `Error calling tool '<name>': Insufficient permissions. Required scope(s): …` (a log filter in `app/factory.py`). Any other tool error logs fastmcp's ERROR line with its traceback.
- **Clients.** `ixora mcp add <client> --role <role>` mints a role-bound service account and prints the client's configuration ([auth/operations.md](auth/operations.md#connect-an-mcp-client)).

### Continuing a paused run

agno continues a paused run without claiming it, so two continues of one run that arrive together would both run its confirmed calls. `app/run_claims.py` claims the run for the duration of each continue: a Postgres advisory lock keyed on the run id (`pg_try_advisory_lock`), which holds across API processes and ends with the database session that holds it.

| Door | Who claims | Second continue gets |
|---|---|---|
| `POST /agents/{id}/runs/{run_id}/continue`, `/teams/...` (streamed, non-streamed, background), a run that rode the durable queue included | `ContinueClaimMiddleware`, for the length of the request | `409 run_continue_in_progress` |
| MCP `continue_run` and the A2A continue (agent or team run) | agno's `continue_paused_run` service, wrapped at startup (`install_continue_claim`), for as long as the continue executes, also after the MCP client left; for a run that rode the durable queue, until its ticket takes the answers | over MCP in the same API process, the first one's result; otherwise a tool error, `run_continue_in_progress: …` |
| Ixora Assistant's `continue_paused_run`, approved or rejected | `app/assistant_approvals.py` (the service's claim inside it is the same claim) | an `error` in the tool result |

- The middleware claims a run only when the caller may read it (they own it, or they are unscoped); otherwise agno answers, so a refusal tells nothing about another caller's run. The service claim comes after agno's own ownership check.
- A continue that answers requirements of a run stored as `PENDING` or `RUNNING`, read under the claim, gets `409 run_running` (on MCP, a tool error). A background continue keeps running after its client leaves, while its claim ends with the request.
- A run that rode the durable queue is also guarded by agno: the continue moves its ticket from paused to queued in one conditional write, and agno refuses the other doors while the ticket is open. A second streamed `background=true` continue sent while the first one's stream is open gets `409 run_continue_in_progress`, not agno's attach to the accepted continue; a later non-streamed one gets agno's queued continue (`202`).
- The claim ends when the continue ends, including one that fails, so the run can be continued again. A later repeat of a finished continue runs nothing: agno does not run a call that already has a result.
- Each claim in flight holds one database connection from a pool of its own, outside the request pool: at most 20 per API process (`CLAIM_CONNECTIONS`), counted against Postgres `max_connections` with the request pool. An Ixora Assistant approval holds two (its own run and the child run). A continue that finds the pool full within a second gets `503 run_continue_busy` with `Retry-After: 1` (on MCP, a tool error), and nothing of it runs. One person (their service accounts included) holds at most 8 claims at once per process (`CLAIMS_PER_PERSON`); a continue over that gets `429 run_continue_limit` with `Retry-After: 1`, so one person cannot take the whole pool.
- Not covered: workflow runs; and a continue whose process dies after its calls ran but before the run was saved (the run still reads PAUSED).
- A background continue (`stream=true`, `background=true`, on a run that did not ride the durable queue) whose process dies mid-continue leaves the run stored as `RUNNING` with its calls unanswered. A continue that answers them gets `409 run_running` from then on, and cancelling the run does not change it. A continue with no `tools` or `requirements` resumes the run from its stored state: agno runs a call stored as confirmed that has no result, and rejects each call still waiting for a confirmation. Then run the request again.
- A run that rode the durable queue and stopped mid-flight (its ticket failed, the run reads `RUNNING` or `ERROR`) goes back on its ticket when it is continued with no answers, whatever `background` says, and a queue worker resumes it. A non-streamed request waits for the worker to finish the run, and answers `202` with status `PENDING` when no worker starts it within 30 seconds or with `background=true`; a streamed one follows the worker's stream, or gets `409` when the run was submitted without streaming.

## Agno patches

`app/_startup.py` imports the patches below before anything else in `app/main.py`. Each rebinds a module attribute of agno that agno looks up at call time.

| Module | agno function | Why |
|---|---|---|
| `app/_agent_load.py` | `agno.agent._storage.from_dict`, `agno.team._storage.from_dict`, `resolve_db_from_config`, the agents router's `resolve_agent` | Finish stored agents on load: skills, model, toolkits, surface ([registry.md](registry.md#skills-on-load)) |
| `app/_approval_mode.py` | `agno.agent._tools.determine_tools_for_model`, `agno.team._tools._determine_tools_for_model` (private) | Apply an agent's approval mode, or the instance default for a team leader, to the run's own copies of its tools ([agents.md](agents.md#approval-mode)) |
| `app/_anthropic_strict_tools.py` | Anthropic request building | Strip schema keywords Anthropic refuses with structured output |
| `app/_describe_no_connect.py` | the agent describe path | List an agent's tools without connecting its MCP toolkits |
| `app/_pin_toolkit_connect.py` | `agno.tools.mcp.mcp._build_fastmcp_client` | A toolkit held to public addresses connects only to an address it resolved and checked (no DNS rebinding past the URL check) |

`app/mcp_runs.py` patches agno too, when `create_agent_os` builds an MCP server: `agno.os.mcp.build_mcp_server`, to put Ixora's run tools in place of agno's, and the two limits on the arguments an approval shows (`agno.os.mcp_elicitation._ARGS_LIMIT`, `agno.os.mcp_results._WAITING_ARGS_LIMIT`). It calls agno's private MCP helpers for scopes, sessions and results. The boot stops when any of these is gone.

`app/_approval_mode.py` relies on three things agno does not promise: every run path in `agno.agent._run` and `agno.team._run` imports the function it wraps inside the function that calls it (`Team._determine_tools_for_model` looks it up on `agno.team._tools`), each run gets its own copy of every `Function` (the patch also skips, and logs as an error, a `Function` that is the toolkit's own), and the model loop decides to pause from `requires_confirmation` on those copies. The boot stops when either function is gone, loses its `agent` (or `team`) or `run_response` parameter, or is imported at module level in `agno.agent._run`, `agno.team._run` or `agno.team.team`. `tests/unit/test_approval_mode.py` runs real agent and team runs (`run` and `arun`, streamed and not, and a continue) and fails when agno moves the pause decision or stops copying tools per run. Check both after an agno upgrade.

## Entry points

| Entry point | Purpose |
|---|---|
| `app/main.py` | The AgentOS API. Loads `app/config/deployments/full.yaml` (or `IAASSIST_DEPLOYMENT_CONFIG`) through `app/factory.py`. Starts the Mapepire pool sweeper, in token mode the daily prune of the decision trail, and by default the schedule poller (`IXORA_SCHEDULER`), the durable queue worker (`IXORA_DURABLE_QUEUE`) and Company OS with Ixora Assistant (`IXORA_COMPANY`, [deployment.md](deployment.md#company-os-and-ixora-assistant)) |
| `app/packs/` | The component registry: packs of agents, teams, workflows and knowledge. See [deployment.md](deployment.md) |
| `app/config/app.yaml` | Quick-prompt suggestions shown in the UI |

## Directory structure

```text
ixora/
├── agents/                 Code agents, instructions/, model helpers (base.py, config.py)
│   ├── tools/ibmi/         IBMiToolkit and the Mapepire backend (see its README)
│   └── utils/              Shared instruction blocks, ixora_tools(), web context
├── knowledge/              Curated knowledge bases
├── learning/               The shared learning machine
├── tools/                  SQL tool YAML and the compiled toolsets.json
├── mapepire/               Mapepire WebSocket client: connection, protocol, pool
├── app/
│   ├── main.py, factory.py
│   ├── packs/              Component registry (catalog/ holds the packs)
│   ├── manifest/           Manifest v3: compile, apply, diff, checks
│   └── config/             app.yaml, deployments/
├── auth/                   Principals, sign-in, access JWTs, roles, caller middleware, audit
├── vault/                  AES-256-GCM secrets, key file, audit
├── connections/            Stored connections (IBM i and Toolbox types) and exploration
├── sources/                An agent's sources: their connections, secrets and Toolbox configuration
├── toolbox/                MCP Toolbox child processes for non-IBM i sources
├── providers/              Model providers: store, routes, probe, key refresh
├── runtime/                Source resolution, run overrides, model wiring, run guard
├── registry/               Agno registry: models, databases, toolkit
├── skills/                 Platform skills store and routes
├── toolkits/               External MCP servers: store, routes, URL guard, runtime MCPTools
├── db/                     Engine, sessions, ixora tables, boot migration
├── config/                 Typed settings (source of example.env)
├── dev/sandbox/            Isolated API + CLI sandbox on Podman
├── _archive/               Experimental code, excluded from lint and coverage
├── agent_models.yaml       Model defaults
└── carbon-ui/              Next.js 16 UI
```
