# Agent runtime

Agents run as database logins stored on the instance (an IBM i user profile, or the login of a Postgres, MySQL, SQLite or other MCP Toolbox source), never under credentials in the environment. This page covers the model, how one tool call picks its connection, exploration, runs and schedules, ownership, and toolkits. Why each rule exists: [DECISIONS.md](DECISIONS.md). Encryption and the threat model: [vault.md](vault.md). Operator procedures for connections and access: [docs/auth/](../auth/README.md).

```text
ixora CLI ──Bearer <JWT | agno_pat_…>──▶ API
                             ├─ principals, sign-in, callers    auth/
                             ├─ vault (AES-256-GCM, key file)   vault/
                             ├─ connections (sign-on, TLS pin)  connections/
                             ├─ sources, model wiring, guards   sources/, runtime/
                             ├─ manifest v3 apply and diff      app/manifest/
                             ├─ toolkits (external MCP servers) toolkits/ ─▶ the toolkit's host
                             ├─ model providers, model catalog  providers/, runtime/ ─▶ the provider's host
                             ├─ IBMiToolkit ─▶ the source's connection ─▶ IBM i
                             └─ Toolbox child process ─▶ the source's connection ─▶ other databases   toolbox/
```

## Terms

| Term | Meaning | Stored in |
|---|---|---|
| principal | A person who signs in, with one role | `ixora.principals`; the role in agno's role store |
| role | A named list of allow-only scopes. `admin` (locked) and `member` ship; admins create others. Edits apply on the next request | agno `ai.agno_authz_*` |
| sign-in key | `ixp_…`, shown once, stored as SHA-256. Exchanged at `POST /auth/token` for a 15-minute access JWT | `ixora.sign_in_keys` |
| service account | An agno machine identity (`agno_pat_…`), minted by a principal, holding a role that principal's own role covers. It runs as `sa:<name>` (its own sessions and traces), sees the published components its role reaches (its owner's included), and its connection reveals are audited to its owner | agno `agno_service_accounts` |
| owner | The principal (or `sa:<name>`) that first applied a stored agent: agno's `components.user_id`. Only the owner or an admin changes the agent. Code agents have no owner | agno `components` |
| connection | One login on one database, of a type (`ibmi` or a Toolbox source type), with its access and stored secrets. It is `personal` (its owner's), `instance` (added by an admin, for every member), or owned by an agent's inline source. An `ibmi` connection also holds its JDBC options and pinned certificate | `ixora.connections`; secrets in `ixora.vault_secrets` |
| source | A named entry in a manifest's `sources:` block, of a type. It names a stored connection (`connection:`, or `ixora agents apply --connection <source>=<name>`) or holds an inline document that the apply stores as a connection the agent owns. Its tools run on that connection for every caller and every schedule; `requires` on an `ibmi` source is optional guidance for the authority they need | `ixora.agent_sources`; the component config |
| run override | Another connection of the source's type that a person names for one run (`ixora agents run --connection <source>=<name>`), when the manifest sets `allow_override: true`. The calls run at the narrower of the two accesses | `ixora.run_overrides` |
| wiring | The model override and the approval mode: instance state that survives applies | `ixora.agent_wiring` |
| toolkit | An external MCP server stored on the instance, in a scope: `personal` (the principal who added it) or `instance` (added by an admin, for everyone). Its header values are vault secrets that every run of an agent using it sends | `ixora.toolkits`; header values in `ixora.vault_secrets` |
| model provider | A named sign-on to a model API. Its name is the model-ID prefix; `anthropic`, `openai` and `google` are built in, agno's providers that take one API key (`deepseek`, `xai`, ...) are custom, any other name is an OpenAI-compatible server. Admin-only | `ixora.model_providers`; key in `ixora.vault_secrets` |
| catalog | The models agents may run: the environment's entries, then the ones admins add | `IXORA_MODELS` and the defaults; `ixora.model_catalog` |
| default model | The catalog model agents run on when nothing else sets one. An admin stores it; unset, the environment default applies | `ixora.runtime_settings` (`default_model`); `IXORA_AGENT_MODEL` |
| approval mode | Whether an agent's confirmation-required tools pause for approval (`confirm`) or run without pausing (`bypass`). The agent's owner or an admin sets an agent's; an admin sets the instance default ([agents.md](../agents.md#approval-mode)) | `ixora.agent_wiring.approval_mode`; `ixora.runtime_settings` (`approval_mode`) |
| version | An agno component version. Apply creates one only when the definition changed, stamped with who applied it (`metadata.ixora.applied_by`) | agno `component_configs` |

## One tool call

1. agno passes the calling `agent` to the toolkit method.
2. The tool's source comes from the stored definition on that agent: `ibmi_tool_sources` for an `ibmi-sql` tool, else `ibmi_default_source` (the source of the manifest's `prebuilt` entry) for a built-in tool. Caller-supplied run `dependencies` cannot change it.
3. The source runs on the connection the apply stored for it, whoever calls, or on the run's override connection. A code-defined agent or team has no source, so the run guard refuses a run of one whose tools, or whose members' tools, include `IBMiToolkit` (409 `agent_needs_conversion`). The run guard refuses a run whose source's connection was removed (409 `source_connection_gone`) or whose personal or agent-owned connection belongs to a disabled owner (409 `connection_owner_disabled`). A tool call that meets either case anyway returns `RUNTIME_CONNECTION_UNAVAILABLE` with that reason in its message.
4. The password reveal is audited to the person the run acts for (for a service account, its owner), when there is one.
5. The connections service returns a cached target: pinned TLS server, JDBC options, pool key `conn:<id>:v<credential_version>`. A cache miss decrypts the password and writes an audit row naming the principal, what acted for them (`via`: `sa:<name>` or `__scheduler__`), the agent and the run.
6. The statement gate follows the connection's `access`: `read only` allows SELECT, WITH and VALUES; `read call` adds CALL; `all` has no lexical gate. `run_tool`, which asks no one, is the exception: it runs only SELECT, WITH and VALUES on every access.
7. The result envelope records `ran_as: USER@SYSTEM`, the connection name, and `via` (`agent` or `override`).

These steps are those of an `ibmi` source. A call on any other source type goes to the agent's MCP Toolbox child process, which holds the source's connection document and secrets ([toolbox/README.md](../../toolbox/README.md)).

Tools declared `confirm: true` run only through `run_write_tool`, which pauses the run for approval. List paused runs with `ixora agents pending`; approve with `ixora agents continue <run> --confirm`.

## Exploration

`ixora explore` (`POST /connections/{ref}/explore`) runs one operation as one of the caller's personal connections or an instance connection, outside any agent run. The rules below are those of an IBM i connection; on a Toolbox type, explore runs the type's own tools ([auth/connections.md](../auth/connections.md#exploration)). Operations: `schemas`, `tables`, `columns`, `related`, `describe`, `validate`, `sql`, `services`, and `tool` (one SQL tool from a manifest).

- It uses the connection's profile, JDBC options and library list, with `access` capped at `read call`.
- It has its own pool, `conn:<id>:v<n>:explore`: two jobs, and a 10-second wait for a free one.
- A person has at most 4 explore requests open at once, each until its response has been read; another gets 429 `rate_limited`.
- Caller SQL runs only as one SELECT, WITH or VALUES statement, with no CALL, no data-change table reference, and none of the denied routines: QCMDEXC, the HTTP functions, SEND_EMAIL, GENERATE_SPREADSHEET, GENERATE_PDF, IFS_RENAME, IFS_UNLINK, RECEIVE_DATA_QUEUE, REMOVE_USER_INDEX_ENTRY, MQSEND, MQRECEIVE*, REPLY_INQUIRY_MESSAGES, CHANGE_USER_PROFILE, the validation list entry functions, and NEXT VALUE FOR. The list is a guardrail, not complete.
- Each request that reaches the connection reveals the password with purpose `explore` (one audit row). Every request, refusals included, writes one `ibmi.explore` log line without statement text.
- Results are envelopes with `meta.via: explore`.

The read-only rule protects against a building assistant's mistakes. It is not a boundary against the connection's owner.

## Runs and schedules

- A run (`POST /agents/{id}/runs`, pinned to a version or not), a continue, and a schedule's creation, change of endpoint or method, and run are refused before the agent loads when the version that would run cannot: an ixora/v2 version (`409 agent_needs_conversion`), a v3 version applied before its sources were stored (`409 agent_needs_apply`), a source whose connection was removed (`409 source_connection_gone`), or a disabled owner's connection (`409 connection_owner_disabled`). The guard reads the agent and the stored schedule as agno's routes do: another caller's draft or schedule gets no `409`, and agno answers.
- A scheduled run, a background run (`start_background_run`) and a Company run use the same connections as a direct run.

**Runtime view** (`runtime/router.py`):

| Route | Returns |
|---|---|
| `GET /agents/{id}/runtime` | One agent as the caller runs it: `id`, `name`, `description`, `source` (`code`, `manifest`, `stored`), `version`, git source, `runnable`, `sources` (each source's connection, type and state), `model` (`id`, `rule`), `approval`, `filesystem`, `schedules` (the caller's own, as `GET /schedules` scopes them; an admin's lists every one). 404 `agent_not_found` |
| `GET /agents:runtime` | The same view for every agent `GET /agents` lists for the caller, in its order: the instance's code agents, then the stored agents the caller sees. One request, a fixed number of queries. `?page=` and `?limit=` (at most 100) answer one page as `{data, meta}`, as `GET /agents` does; without them the answer is the whole list. A shared store's `filesystem.store.agents` is null here and filled in `GET /agents/{id}/runtime` |
| `GET /agents/{id}/inspect` | Every agno setting of the agent as the instance builds it for a run: `id`, `name`, `source`, `version`, `agno_version`, and `settings`, one row per parameter of agno's `Agent.__init__` with `section`, `value`, `default` (agno's) and `source` (`manifest`, `stored`, `code`, `override`, `ixora`, `default`). A model shows as agno stores it (no key or URL); `dependencies` is left out. 404 `agent_not_found`, 422 `agent_not_loadable` |

- `GET /agents/{id}/runtime` and `GET /agents/{id}/inspect` need `agents:read` or `agents:<id>:read`.
- `GET /agents/{id}/runtime`, `GET /agents/{id}/inspect`, `PUT /agents/{id}/model`, `GET /agents/{id}/versions`, `POST /agents/{id}/versions/{v}/current` and `DELETE /agents/{id}` read a stored agent as agno's routes do: the caller's own, unowned or published. Another caller's draft is `404 agent_not_found`, for a service account its owner's included. `GET /agents/{id}/versions` lists a published agent's draft versions only to its owner and admins (an unowned agent's to everyone), as agno's `GET /components/{id}/configs` does.
- `GET /agents:runtime` admits a caller who may read some agents, as `GET /agents` does: `agents:read` (or `agents:*:read`) lists every agent the caller sees, and per-agent scopes (`agents:<id>:read`, from a role or a service account) list only those agents. A caller who may read no agent gets `403 insufficient_scope`.
- `GET /agents` leaves out a stored agent whose config agno cannot build; `GET /agents:runtime` still lists it.

## Owners and models

- `POST /manifests:apply` stamps the owner when it creates an agent: the caller's name, or `sa:<name>` for a service account.
- Any later apply, and a rollback (`POST /agents/{id}/versions/{v}/current`), is refused to anyone but the owner or an admin (`403 not_agent_owner`), as agno's own component routes do. An unowned stored agent is admin-only to change. Every caller holding the route scope still sees and runs the agent.
- `PUT /agents/{id}/model` (`ixora agents set-model`) sets the agent's default model, or clears it with `{"model": null}` (`--clear`). Only the owner or an admin may; code agents are admin-only.
- `POST /agents/{id}/runs` takes an optional form field `model`: a catalog model for that one run (`ixora agents run <id> '…' --model <provider:id>`). A model outside the catalog is refused with `400 model_not_in_catalog`; one that cannot be built, `400 model_unavailable`. It changes only that run's copy of the agent.
- `POST /eval-runs` with `model_id` and `model_provider` runs the eval on `<provider>:<model_id>` (lowercased, as agno builds it), which must be in the catalog too (`400 model_not_in_catalog`). So must the judge model of each case of `POST /eval-suites`.

Model resolution order: [config.md](../config.md#model-selection).

## Model providers and the catalog

Changes are admin-only, by the scope `config:write`, which members do not hold. Members read the catalog with `GET /models` and the default model with `GET /models/default` (`config:read`). Every change applies on the next request or model call, with no restart.

**Catalog** (`runtime/models.py`, `app/models_router.py`):

| Route | Success | Refusals |
|---|---|---|
| `GET /models` | 200: `[{model, provider, id, source, provider_source, added_by, added_at, default}]`. `source` is `environment` or `api`; `provider_source` is `api`, `environment`, `agno`, or null when no provider serves the prefix yet; `default` is true on the default model only | none |
| `POST /models` `{"model": "provider:id"}` | 201 `created`, or 200 `unchanged` when the catalog holds it | `422 invalid_request` (the shape), `400 model_unavailable` (it does not build, or its prefix names no provider) |
| `DELETE /models/{model}` | 204 | `404 model_not_found`, `409 model_from_environment`, `409 model_in_use` (the stored default model, or `agents`: existing agents whose `set-model` override is the model) |
| `GET /models/default` | 200: `{model, source}`. `source` is `api` when an admin stored it, else `environment` | none |
| `PUT /models/default` `{"model": "provider:id"}` | 200: `{model, source: "api", previous}` | `400 model_not_in_catalog` (add it first with `ixora models add`), `400 model_unavailable` (it does not build) |
| `DELETE /models/default` | 204, also when none is stored. The environment default applies again | none |

A default model change applies at once in the API process that takes it, and within 5 seconds in every other process on the database. It reaches every agent, team member and team leader on the default, the learning stores and the `query_web` sub-agent, unless a `set-model` override or an environment pin sets their model ([config.md](../config.md#default-model)). A run in flight finishes on its model.

A prefix that is not `anthropic`, `openai`, `google`, a custom provider, an environment provider or an agno provider needs a stored provider. A built-in or custom prefix with no provider is accepted; runs on it fail until an admin adds the provider. A manifest agent that prefers a removed model runs the default on its next load. A schedule that pins a removed model fails with `model_not_in_catalog`.

**Providers** (`providers/`):

| Route | Body | Success |
|---|---|---|
| `GET /model-providers` | none | 200: the environment providers (`source: "environment"`), then the stored ones |
| `GET /model-providers/supported` | none | 200: the custom providers this image can add, by name: `[{name, kind: "custom", key_variable, checks_key, base_url}]` |
| `POST /model-providers` | `{"name", "base_url"?, "api_key"?}` | 201, with `served_models` and `warning` |
| `PATCH /model-providers/{name}` | `{"base_url"?, "api_key"?}` | 200; `credential_version` goes up |
| `POST /model-providers/{name}/check` | none | 200; sets `last_checked_at` |
| `DELETE /model-providers/{name}` | none | 204 |

Add and update send one request with the key that lists the provider's models, and store nothing unless the key is accepted. A new URL for a provider with a key needs the key again: the API never sends a stored key to a new host.

| `error_id` | HTTP | When |
|---|---|---|
| `invalid_provider` | 422 | A bad name, a URL on a built-in or custom provider, no URL for an OpenAI-compatible provider, no key for a built-in or custom provider, nothing to change |
| `provider_not_found` | 404 | No stored provider has the name |
| `provider_name_reserved` | 409 | `custom`, `openai-compatible`, or another name agno resolves (`ollama`, `vllm`, ...) |
| `provider_from_environment` | 409 | The environment holds the name |
| `provider_name_taken` | 409 | A stored provider has the name |
| `provider_in_use` | 409 | Models name the provider (`models: [{model, source}]`) |
| `provider_url_refused` | 400 | The URL rule ([config.md](../config.md#model-providers)) |
| `provider_key_required` | 400 | A new URL without the key |
| `provider_auth_failed` | 400 | The provider refused the key (`upstream_status`, `upstream_error`) |
| `provider_unreachable` | 400 | No usable answer (`upstream_status`) |
| `credential_unreadable` | 409 | Check: the stored key no longer decrypts |
| `vault_unavailable` | 503 | No key file |

Probe failures are 400, never 401 (clients retry a 401 with a fresh token) or 5xx (clients retry it, and each retry sends the key again).

## Toolkits and skills

A toolkit is an external MCP server stored on the instance (`ixora toolkits add`). A manifest lists it under `toolkits`; every call through it sends data to the toolkit's host, outside the instance. Full reference: [toolkits.md](../toolkits.md).

**Scopes.** Skills and toolkits each live in one scope, as Claude Code's MCP and settings scopes do:

| Scope | Holds | Who writes | Who sees and uses it |
|---|---|---|---|
| `builtin` | The image's `.skills/`; the `web` toolkit, and `slack` while `SLACK_TOKEN` is set | The image | Everyone |
| `instance` | Shared skills and toolkits | Admins | Everyone |
| `personal` | One person's skills and toolkits | That person | Skills: everyone reads them. Toolkits: that person; admins list and delete them |

Names are unique within a scope: `builtin`, `instance`, and each person's `personal` scope are separate namespaces. A name resolves for the caller, or at apply for the applier: their personal item, then the instance one, then the builtin one. A bare name never reaches anyone else's personal item, admins included. Skills carry no credentials, so a manifest may name another member's personal skill as `owner/name`; a manifest can never name another person's personal toolkit. `IXORA_MEMBER_TOOLKITS=false` stops members adding personal toolkits; instance toolkits stay usable.

- **Credentials.** Header values live in the vault, under the toolkit row's owner (for an instance toolkit, the admin who added it). Every run sends the stored values, whoever calls the agent. A personal toolkit is usable only by agents its owner applied, so it lends its owner's credential to the people who run those agents, as a named connection does. A disabled owner's personal toolkit does not run: agents load without it and `test` refuses (`toolkit_owner_disabled`). An instance toolkit's values belong to the instance: disabling the admin who added it does not stop it, and removing that admin moves the toolkit and its values to the admin who removes them.
- **Who.** Anyone adds a personal toolkit; only its owner changes it, the owner or an admin removes it. Admins add, change, and remove instance toolkits.
- **Reach.** A member's personal toolkit reaches only `https` URLs whose host resolves to public addresses, never this stack's services. An instance toolkit, and an enabled admin's personal one, may use any `http` or `https` URL. The check runs on add, on a URL change, on test, and every time a run connects.
- **stdio.** Not supported through the API. Run the server as a sidecar that exposes HTTP and add the sidecar's URL.

Platform skills (`ixora agents skills push`) go to your personal scope, or with `--scope instance` (admin) to the instance scope. See [skills.md](../skills.md).

## Commands

Routes, scopes and error ids behind these commands: [docs/auth/reference.md](../auth/reference.md).

| Command | Does |
|---|---|
| `ixora connections add \| list \| get \| check \| update \| remove` | Stored sign-ons. `add` shows the certificate and asks you to trust it |
| `ixora agents init <dir> [--source-type <type>]` | Create a starter agent folder with an `agent.md`: one inline source, `main`, one tool, and starter instructions |
| `ixora agents apply \| diff <manifest \| dir> [--connection <source>=<name>]` | Send the definition; a new version only if it changed. Reports change classes and authority findings |
| `ixora agents sources <agent>`, `ixora agents sources check <agent>` | Each source's connection, scope, access and state; connect to each now |
| `ixora agents call <agent> <tool>` | Run one tool on the agent's own connection, without a model |
| `ixora agents prebuilt [<type>]` | The Toolbox types and their prebuilt toolsets |
| `ixora teams apply \| diff <manifest \| dir>` | Send a team manifest |
| `ixora agents get \| versions \| rollback \| set-model` | Sources, resolved model, version history |
| `ixora agents inspect [<agent>] [--all \| --changed]` | Every agno setting the agent runs with, its default and where it comes from |
| `ixora agents run <agent> '<message>' [--model <provider:id>] [--connection <source>=<name>]` | Run an agent, optionally on another catalog model or another connection |
| `ixora agents pending \| continue` | Paused runs awaiting approval, and approving them |
| `ixora login \| logout \| whoami \| ui` | Sign in (password or one-time code), sign out, show who you are, open the UI signed in |
| `ixora users list \| invite \| role \| disable \| enable \| reset \| remove` | The people who sign in (admin). `remove` deletes a user and all their data for good |
| `ixora roles list \| show \| create \| edit \| delete \| reset \| scopes` | Roles: who holds what, and what each grants (writes are admin-only) |
| `ixora sa create \| role \| list \| revoke \| rotate` | Service accounts for CI and products. Each holds a role (`ixora roles`); a per-agent role holds scopes like `agents:<id>:run` |
| `ixora mcp add <client> --role <role>` | Mint a role-bound service account and print the configuration for an MCP client |
| `ixora audit [changes \| decisions]` | agno's audit trails: role and assignment changes, and every authenticated request (admin) |
| `ixora secrets set \| list \| remove` | Instance secrets such as integration keys (admin; applied at restart). Model provider settings are refused |
| `ixora models list \| add \| remove` | The model catalog. `add` and `remove` are admin-only and apply at once |
| `ixora models default [<provider:id>] [--clear]` | Show, set or clear the default model (setting and clearing are admin-only). Agents on the default use a change on their next request |
| `ixora models providers list \| add \| update \| check \| remove` | Model providers (admin). A new key applies on the next model call |
| `ixora toolkits add \| list \| get \| update \| remove \| test` | External MCP servers agents can call. Header values are prompted, never on the command line |
| `ixora explore -c <connection> schemas \| tables \| columns \| related \| describe \| validate \| sql \| services \| tool` | Read a database as one of your connections or an instance connection (`-c`) |

## Known limits

- Authority checks and static checks warn and are best effort. `unknown` means the check could not run, not that the authority is missing.
- The IBM service authority map covers 40 services (`app/manifest/ibm_services.py`). Other IBM routines get a note that points at their documentation. Findings checked through a profile with `*ALLOBJ` carry a note.
- Learning memory uses one shared namespace.
- A toolkit held to public addresses connects only to an address it checked, so DNS rebinding reaches no private address, except through an egress proxy (`HTTPS_PROXY`), which looks the host up itself ([toolkits.md](../toolkits.md#url-rule)).
- `explore schemas` and `explore tables` list at most 100 rows (flagged `truncated`). `validate` only parses, with the connection's naming. `describe` needs `read call` or `all`. The deny-list does not cover every routine with side effects.

Open items and verification status: [DECISIONS.md](DECISIONS.md#deferred).
