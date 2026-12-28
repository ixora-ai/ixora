# Auth reference

A lookup page for the auth, connection and vault surface: routes, scopes, commands, environment variables, credential formats, tables, error ids and modules. For the model behind these entries, see [README.md](README.md). Where another page is the full per-item reference, the entry here is short and links to it.

## HTTP routes

Paths are relative to the AgentOS mount. The scope column is the scope the route requires. `agent_os:admin` (the `admin` role) satisfies every scope. The shipped `member` role holds `connections:*` but no `users:*` or `vault:*` scope (`auth/roles.py`, `MEMBER_V1`); roles themselves live in agno's role store ([authentication.md → Roles](authentication.md#roles)). Response bodies are listed in [auth/README.md → Routes](../../auth/README.md#routes) for `/auth`, and in the router modules for the rest.

### Auth (`auth/router.py`)

| Route | Scope | Notes |
|---|---|---|
| `POST /auth/login` | public | Body `{name, password}` or `{code, password?}`, plus `client` (`cli` default, or `browser`) and `label`. Returns a JWT and the plaintext sign-in key (shown once). Rate limited. |
| `POST /auth/token` | public | `Authorization: Bearer ixp_…`. Returns a 15-minute access JWT with the user's current role. Rate limited. |
| `POST /auth/logout` | public | `Authorization: Bearer ixp_…`. Revokes that key; `204`, idempotent. Rate limited. |
| `GET /auth/me` | any caller | User, kind (`user`, `service_account`, `scheduler`), role, scopes and credential. |
| `GET /auth/scopes` | any caller | The scope matrix: per resource and action, `{scope, privileged, reserved, held}`. `reserved`: only the admin role holds it. |
| `POST /auth/login-links` | any caller | A 60-second browser sign-in code. Service accounts and scheduled runs get `403 people_only`. |
| `GET /auth/users` | `users:read` | List users. |
| `POST /auth/users` | `users:write` | Invite `{name?, email?, role?, expires_in_hours?}`: any existing role, or the default role; without a name, one is made from the email. Returns the `ixc_` code. |
| `PATCH /auth/users/{name}` | `users:write` | Set `{role?, email?, allow_control_plane?}`. A role resyncs the user's service accounts and revokes nothing. A changed or cleared email, `allow_control_plane: false`, and a promotion to admin without the allowance revoke the user's os.agno.com sign-in. Returns `{user, resynced_service_accounts}`. |
| `GET`, `PUT`, `DELETE /auth/control-plane` | `agent_os:admin` | Read, set `{os_id, public_key, join_mode?}`, or remove the os.agno.com connection ([operations](operations.md#sign-in-from-osagnocom)). |
| `POST /auth/users/{name}:disable` | `users:write` | Sign out everywhere, void unused codes, revoke service accounts. Idempotent. |
| `POST /auth/users/{name}:enable` | `users:write` | Clear `disabled_at` and, for a disabled user, the password; an enabled user is unchanged. Returns no credential. |
| `POST /auth/users/{name}:reset` | `users:write` | Issue an invite code (not yet activated) or a reset code. |
| `DELETE /auth/users/{name}[?dry_run=true]` | `users:delete` | Remove the user and all their data in one transaction. A dry run rolls back. |

Every user write also refuses a service account or a scheduled run (`403 people_only`), admin-role accounts included.

Under `IXORA_AUTH=none`, `/auth/login`, `/auth/token`, `/auth/logout`, `/auth/login-links`, `/auth/users*`, `/auth/roles*` and `/auth/service-accounts*` answer `409 auth_disabled`.

### Roles (`auth/roles_router.py`)

| Route | Scope | Notes |
|---|---|---|
| `GET /auth/roles` | any caller | Every role for an admin; for anyone else the roles they may give their service accounts (`grantable`) and their own. Holder counts are `null` for a non-admin. `scheduler` is never `grantable`. |
| `GET /auth/roles/{name}` | any caller | `404 role_not_found` also for a role the caller may not see. |
| `POST /auth/roles` | `agent_os:admin` | Create `{name, scopes, description?}`. Names: 1-32 characters of a-z, 0-9, `_`, `-`, starting with a letter; not `admin`, `member` or `scheduler`. |
| `PATCH /auth/roles/{name}` | `agent_os:admin` | `{scopes?, description?, default?: true}`. A scopes edit resyncs the service accounts it reaches; returns `{role, resynced_service_accounts}`. `409 role_locked` for `admin` and `scheduler`. |
| `DELETE /auth/roles/{name}` | `agent_os:admin` | `409 role_locked`, `409 role_default`, or `409 role_in_use` (with `users` and `service_accounts`). |
| `POST /auth/roles/{name}:reset` | `agent_os:admin` | `admin`, `member` or `scheduler` back to the shipped template, re-created if deleted; `409 role_not_builtin` otherwise. |

The four writes refuse a service account (`403 people_only`). A role's scopes are allow-only: cells of the scope matrix or `<agents|teams|workflows>:<id>:<action>` (`400 invalid_scope`), never `agent_os:admin`, `users:write`, `users:delete`, `config:write`, `vault:write` or `vault:delete` (`400 scope_reserved`).

### agno's role API (`/authz`)

Mounted in token mode. Every `GET /authz/*` needs `agent_os:admin`. Every other method on `/authz` and `/authz/*` gets `403 authz_read_only`: roles and role assignments change through ixora's routes only. Roles show there as slugs (`role:member`).

The audit trail is read here, by admins only (a member, or a member-role service account, gets `403 insufficient_scope`):

| Route | Returns |
|---|---|
| `GET /authz/audit` | The change trail, newest first: `{"data": [{"created_at", "actor", "action", "target", "before", "after"}], "meta": {"page", "limit", "total_pages", "total_count", "search_time_ms"}}`. |
| `GET /authz/decisions` | The decision trail, newest first: `{"data": [{"created_at", "actor", "action", "target", "metadata": {"required", "token", "scopes"}}], "meta": {…}}`. |

Both take `limit` (1 to 1000, default 100), `page` (from 1), `search` (case-insensitive substring of actor, action and target, up to 200 characters; `%` and `_` match literally), `sort_by` (`created_at`, `actor`, `action` or `target`) and `sort_order` (`asc` or `desc`, default `desc`). `created_at` is epoch seconds and rows carry no id, so rows within one second can move between pages. There is no date filter. Reading the decision trail writes a row for the read itself. Under `IXORA_AUTH=none` the routes are not mounted (`404`). What the rows hold: [auth/README.md → Audit trail](../../auth/README.md#audit-trail).

### agno's filesystem routes (`/filesystem`)

agno mounts `GET /filesystem/namespaces`, `/files`, `/entries`, `/content` and `/search` on every instance. They browse the stores of manifest agents and, since agno 3.3, the Company files (wiki, Goal, Task and notes folders). `CallerMiddleware` asks `agents:read` for them (`403 insufficient_scope` without it), and agno's own gate asks no scope there (`AGNO_SCOPE_OVERRIDES`), because agno's map asks `filesystem:read`, which only `admin` holds. agno then filters what it returns: an agent's store only for a caller who may read the agent, each caller's own files of a user store, and the Company files only with `wiki:read` (Task files: `tasks:read` as well). The routes are read-only; no other method is mapped. See [filesystems.md](../filesystems.md).

The shared stores have routes of their own: `GET /file-stores` and `GET /file-stores/{name}` (`agents:read`), and `PUT /file-stores/{name}` (`components:write`; the store's owner or an admin, `403 not_file_store_owner` for anyone else).

### Service accounts (`auth/sa_router.py`, and agno routes)

| Route | Scope | Notes |
|---|---|---|
| `GET /auth/service-accounts[?include_revoked=true]` | `service_accounts:read` | Accounts with their `role` and `clamped`, by owner then name: an admin's every account, anyone else's their own. The scheduler's account, `scheduler-worker`, has no owner, role `scheduler` and `system: true`. |
| `POST /auth/service-accounts` | `service_accounts:write` | Mint `{name, role, allow_privileged?, expires_in_days?, never_expires?}`, people only. Stored scopes: the meet of the role's scopes and the caller's role's. `404 role_not_found` (also for a role beyond the caller's, which the role routes hide), `400 privileged_scopes`, `403 service_account_lifetime` (a member's account lives at most 90 days), `409 service_account_name_taken`, `409 service_account_exists`, `409 role_reserved` for the `scheduler` role, `403 system_service_account` for the name `scheduler-worker`. Returns the token once. |
| `PATCH /auth/service-accounts/{name}` | `service_accounts:write` | Set `{role, allow_privileged?}` on the caller's active account (an admin: anyone's), people only, under the mint's checks against the owner's role. An admin gets `403 role_exceeds_owner` for a role beyond the owner's. `409 role_reserved` for the `scheduler` role, `403 system_service_account` for `scheduler-worker`. |
| `GET /service-accounts` | `service_accounts:read` | agno's listing. |
| `POST /service-accounts` | `service_accounts:write` | agno's mint: refused for every caller, `403 service_account_mint_moved`. |
| `DELETE /service-accounts/{id}` | `service_accounts:delete` | agno's revoke; recorded in the auth audit trail. `403 system_service_account` for `scheduler-worker`. |
| `PATCH /service-accounts/{id}`, `POST` and `DELETE /service-accounts/{id}/tokens…` | `service_accounts:write`, `:delete` | agno's suspend and named tokens: refused for every caller, `403 service_account_write_refused`. |

Under `IXORA_AUTH=none`, `DELETE /service-accounts*` answers `409 auth_disabled`.

An account's stored scopes follow its role and its owner's role: every role scopes edit or reset, owner role change and boot resyncs them (clamping or widening, never revoking), and the routes evict the re-scoped accounts from agno's verifier cache. An account minted before roles holds none until `PATCH /auth/service-accounts/{name}` gives it one.

An account's agno identity is `sa:<name>`, not its owner's. It sees what agno shows any caller, within its role's scopes: its own components, unowned ones, and every published one, its owner's included. A role holding `agents:<id>:read` and `agents:<id>:run` lists, reads and runs that agent over REST, and runs it over `/mcp`; listing it there with `get_agentos_config` also needs `config:read`. It reaches nothing else. The account changes only the components it created (owned by `sa:<name>`); a write to its owner's gets `403`. A draft or an archived component stays its owner's: the account gets `404`, as every other caller does. Its sessions, memories and traces are stored under `sa:<name>`, apart from its owner's.

agno checks more than a route's own scope on three routes. Give an account a role with these in mind:

- `POST /eval-runs` and `POST /eval-suites` need `run` on the target agent or team (`agents:<id>:run`) as well as `evals:write`; otherwise `403 Access denied to run this agent`.
- Continuing a workflow run that has a pending admin-required approval needs `approvals:write` as well as `workflows:run`.
- `GET /config` lists only the code-defined agents, teams and workflows the account can read. Stored ones are on `GET /agents`, `GET /teams` and `GET /workflows` (`ixora agents list`) and in the `/mcp` tool `get_agentos_config`, filtered the same way.

Ixora's run guard adds two checks of its own. A run or a continue of a team needs `agents:<id>:run` for every stored agent the team runs, nested teams' members included, as well as the team's run scope, and a stored workflow needs it for the stored agents its steps run; otherwise `403 member_run_denied`, naming the team or workflow and the member in `agent`. The guard checks this when agno starts the run, so it holds over REST, the run queue, `/mcp`, A2A and Ixora Assistant, against the scopes of the user or service account the run belongs to; a run whose caller scopes cannot be found is refused. A request from agno's scheduler with no schedule owner may not run or continue a stored agent, team or workflow: `403 run_owner_required`, "This run has no owner: a schedule or task must belong to a user or service account to run an agent, team or workflow." Applying a team manifest needs the same member scopes ([teams.md](../teams.md#runs)).

### Connections (`connections/router.py`)

A connection is `personal` (its owner's) or `instance` (every member reads, checks and explores it; admins add, change and remove it). `{ref}` is an id, a name (the caller's personal connection, else the instance one; `?scope=personal|instance` picks), or `<owner>/<name>` for an admin. An agent-owned connection (an `ixora/v3` agent's inline source) is named by its id and changes only through `ixora agents apply`. Every route that returns a connection returns its view: type, scope, owner, access, the document with `${NAME}` references, the names of its secrets (never their values), and `used_by`, the agents that use it among those the caller may read.

| Route | Scope | Notes |
|---|---|---|
| `POST /connections/probe` | `connections:write` | Body `{host, port=8076}`. Reads an IBM i Mapepire daemon's TLS certificate without verifying it: fingerprint, subject, issuer, `not_after`, `self_signed`. |
| `POST /connections` | `connections:write` | Body `{name, scope="personal", document, secrets}`. The document's `type` is `ibmi` or a Toolbox source type; an `ibmi` document carries its pinned `fingerprint`. Signs on before storing; `201`. `scope: instance` is admin-only. |
| `GET /connections[?all=true][&type=…][&scope=…]` | `connections:read` | The caller's personal connections and every instance one. `all=true` (every owner's, agent-owned ones included) without admin is `403 admin_required`. |
| `GET /connections/{ref}` | `connections:read` | One connection. |
| `PATCH /connections/{ref}` | `connections:write` | Body `{document?, secrets}`: a changed document (same type) or new secret values. Signs on with the new values, then bumps `credential_version`. `409 connection_managed` for an agent-owned connection. |
| `POST /connections/{ref}/check` | `connections:write` | Sign on again; an IBM i also refreshes its system name, release, special authorities and group profile. |
| `POST /connections/{ref}/explore` | `connections:run` | One operation as one of the caller's personal connections or an instance connection. On an IBM i it is read-only (access capped at `read call`, one SELECT, WITH or VALUES). On a Toolbox type, `sql` runs through the type's `execute_sql` tool and is limited only by the login's grants ([connections.md → Exploration](connections.md#exploration)). |
| `DELETE /connections/{ref}` | `connections:delete` | `409 connection_in_use` while an agent's source uses the connection; `409 connection_managed` for an agent-owned connection. Deletes its vault secrets. |

### Agent runtime (`runtime/router.py`)

| Route | Scope | Notes |
|---|---|---|
| `GET /agents/{agent_id}/runtime` | `agents:read` | Not in ixora's map; agno's default `GET /agents/*` covers it (its `*` also matches `/`). Sources with each one's connection, type and state, `runnable`, model, approval mode, file system and the caller's own schedules. |
| `GET /agents/{agent_id}/inspect` | `agents:read` | Same agno mapping as `GET …/runtime`. Every agno setting the agent runs with, agno's default and the value's source. `422 agent_not_loadable` when agno cannot rebuild a stored agent. |
| `GET /agents:runtime` | `agents:read`, or read on some agents | In ixora's map. The runtime view of each agent `GET /agents` lists for the caller, limited to the agents the caller may read: per-agent scopes (`agents:<id>:read`) list those agents. A caller who may read no agent gets `403 insufficient_scope`. |
| `GET /agents/{agent_id}/sources` | `agents:read` | Same agno mapping as `GET …/runtime`. An `ixora/v3` agent's sources ([agent-builder.md](../agent-builder.md#database-sources-ixorav3-prototype)). |
| `POST /agents/{agent_id}/sources:check` | `components:write` | Connect to each source now. Agent owner or admin only. |
| `POST /agents/{agent_id}/tools/{tool}:call` | `components:write` | Run one tool on the agent's own connection, without a model. Agent owner or admin only. |
| `PUT /agents/{agent_id}/model` | `components:write` | Set or clear the agent's model. Agent owner or admin only. `409 model_not_overridable` for an agent built in Studio. |
| `PUT /agents/{agent_id}/approval-mode` | `components:write` | Set or clear the agent's approval mode ([agents.md](../agents.md#approval-mode)). |

The run guard's refusals on runs and schedules (`409 source_connection_gone`, `409 connection_owner_disabled` and the others): [connections.md → Run guard](connections.md#run-guard).

### Vault (`vault/router.py`)

| Route | Scope | Notes |
|---|---|---|
| `GET /secrets` | `vault:read` | Instance secrets (`instance.env`) only: names and timestamps, never values. |
| `PUT /secrets/{name}` | `vault:write` | Body `{value}`; `204`. `422 invalid_secret_name` for a refused name, `422 invalid_secret_value` for a value with a NUL character. |
| `DELETE /secrets/{name}` | `vault:delete` | `204`; `404 secret_not_found`. |
| `GET /interfaces` | `vault:read` | Slack bots and their status; never the token or signing secret ([interfaces.md](../interfaces.md)). |
| `PUT /interfaces/slack/{agent\|team}/{id}` | `vault:write` | Body `{token, signing_secret, default_role?}`. Applies on the next restart. |
| `DELETE /interfaces/slack/{agent\|team}/{id}` | `vault:delete` | `204`; `404 interface_not_found`. |
| `GET /vault/status` | `vault:read` | `active_key_id`, `key_ids`, `rows_by_key_id`, `secrets`. |
| `POST /vault/rotate` | `vault:write` | Re-encrypt every secret sealed with another key under the active key, all or nothing. `409 rotation_failed`. |

### MCP (agno's server, `/mcp`)

| Route | Scope | Notes |
|---|---|---|
| `/mcp`, `/mcp/*` (streamable HTTP) | any caller | 9 tools: agno's eight built-ins, of which `run_agent` and `run_team` are Ixora's own, and `get_run`. Each tool checks the scope of the REST route it stands for, and ownership. Server name `ixora`, with instructions. |
| `GET /mcp/server-card` | public | The card's `title` is the server name and `remotes[0].url` the URL a client connects to. |
| `GET /mcp-tools` | any caller | The published tools the caller can run, the built-in tools and whether they are served: `{builtin_enabled, builtin, tools}`. |
| `POST /mcp-tools` | `components:write`, owner or admin | Body `{kind, component_id, name?, description?}`. Publishes an agent or team as a tool. `403 not_agent_owner`, `404 agent_not_found` / `team_not_found`, `409 mcp_tool_exists` / `mcp_tool_name_taken`, `422 mcp_tool_name_invalid` / `description_required`. |
| `PATCH /mcp-tools/{name}` | `components:write`, owner or admin | Body `{name?, description?}`; a null description shows the agent's or team's own. `404 mcp_tool_not_found`. |
| `DELETE /mcp-tools/{name}` | `components:write`, owner or admin | `204`. |
| `PUT /mcp-tools:builtin` | `config:write` | Body `{enabled}`. Serve or hide the built-in tools for every client. `204`. |

`ixora mcp add <client> --role <role>` mints a service account for a client and prints its configuration ([operations.md](operations.md#connect-an-mcp-client)). `/mcp` answers on any `Host` in token mode; no setting restricts it.

## Public paths

These paths take no credential (`auth/scopes.py`):

- ixora's list, passed to agno as `excluded_route_paths`: `/auth/login`, `/auth/token`, `/auth/logout`, `/healthz`, `/favicon.ico`.
- agno's own: `/`, `/health`, `/info`, `/docs`, `/redoc`, `/openapi.json`, `/docs/oauth2-redirect`, and the MCP server card path (`agno.os.config.MCP_SERVER_CARD_PATH`).

Every other route needs a credential in token mode. A route with no policy is admin-only (`403 route_unmapped` for others).

## CLI commands

Commands use the release names (`ixora`, `~/.ixora`). Flags and output for each command are in the ixora-cli repo: `docs/runtime/access.md`, `docs/runtime/roles.md`, `docs/runtime/audit.md`, `docs/runtime/mcp.md`, `docs/runtime/connections.md`, `docs/runtime/agents.md`, `docs/runtime/explore.md`, `docs/runtime/secrets.md`, `docs/instances.md` and `docs/configuration.md`.

Global flags on every AgentOS command:

- `-i, --instance <name>`: the configured instance to target.
- `--url <url>`: the AgentOS endpoint; skips instance resolution.
- `--key <key>`: the credential for this invocation, an `agno_pat_…` service-account token or an `ixp_…` sign-in key. Without it, the CLI uses the instance's `SYSTEM_<ID>_AGENTOS_KEY` from `~/.ixora/.env`.

| Command | Route | Who |
|---|---|---|
| `ixora login [--invite <ixc_…>] [--user] [--password-stdin] [--label]` | `POST /auth/login` | anyone with a password or code |
| `ixora logout` | `POST /auth/logout` | a person signed in with `ixp_` (refuses `agno_pat_`) |
| `ixora whoami` | `GET /auth/me` | any caller |
| `ixora ui [--ui-url]` | `POST /auth/login-links` | people |
| `ixora users list` | `GET /auth/users` | admin |
| `ixora users invite [name] [--role <role>] [--expires-in-hours]` (no `--role`: the default role) | `POST /auth/users` | admin |
| `ixora users role [name] [role]` | `PATCH /auth/users/{name}` | admin |
| `ixora users disable [name] [--yes]` | `POST /auth/users/{name}:disable` | admin |
| `ixora users enable [name]` | `POST /auth/users/{name}:enable` | admin |
| `ixora users reset [name] [--expires-in-hours]` | `POST /auth/users/{name}:reset` | admin |
| `ixora users remove [name] [--yes]` | `DELETE /auth/users/{name}` (previewed with `?dry_run=true` unless `--yes`) | admin |
| `ixora roles list \| show [name]` | `GET /auth/roles`, `GET /auth/roles/{name}` | any caller |
| `ixora roles create <name> --scope …` \| `edit [name]` \| `delete [name]` \| `reset [name]` | `POST`, `PATCH`, `DELETE /auth/roles…`, `POST /auth/roles/{name}:reset` | admin |
| `ixora roles scopes [--role <name>]` | `GET /auth/scopes` | any caller |
| `ixora audit [changes] [--limit] [--page] [--search] [--since]`, `ixora audit decisions …` | `GET /authz/audit`, `GET /authz/decisions` | admin |
| `ixora service-accounts create [name] --role <role> [--allow-privileged] [--expires-in-days\|--never-expires]` (alias `sa`) | `POST /auth/service-accounts` | people |
| `ixora sa role [name] [role] [--allow-privileged]` | `PATCH /auth/service-accounts/{name}` | owner; admins any |
| `ixora sa list [--all] [--mine]` | `GET /auth/service-accounts` | own accounts; admins see every owner's |
| `ixora mcp add <client> [--role <role>] [--name <account>] [--server <key>] [--allow-privileged] [--expires-in-days\|--never-expires]` | `GET /mcp/server-card`, then `POST /auth/service-accounts` | people; the role must be grantable and not hold `agent_os:admin` |
| `ixora mcp tools add\|list\|update\|remove` | `/mcp-tools`, `/mcp-tools/{name}` | the owner of the agent or team, or an admin; `list` any caller |
| `ixora mcp tools builtin on\|off` | `PUT /mcp-tools:builtin` | admin |
| `ixora sa revoke [name\|id]` | `DELETE /service-accounts/{id}` | `service_accounts:delete` (agno isolation: own accounts; admins any) |
| `ixora sa rotate [name]` | `DELETE /service-accounts/{id}`, then `POST /auth/service-accounts` with the same role | owner |
| `ixora connections add <name> (-f <file> \| --type <type> [--host] [--port] [--user] [--database] [--set k=v]) [--option k=v] [--scope] [--password-stdin] [--trust fp\|--yes]` | `POST /connections` (an IBM i: `POST /connections/probe` first) | `connections:write`; `--scope instance`: admin |
| `ixora connections list [--all] [--type] [--scope]` | `GET /connections` | personal and instance; admin for `--all` |
| `ixora connections get [name]` | `GET /connections/{ref}` | personal and instance; admin for `<owner>/<name>` |
| `ixora connections check [name]` | `POST /connections/{ref}/check` | `connections:write` |
| `ixora connections update [name] [-f] [--set] [--unset] [--option] [--unset-option] [--password-stdin] [--secret NAME] [--trust-new-certificate]` | `PATCH /connections/{ref}` (`--trust-new-certificate`: `GET /connections/{ref}` and `POST /connections/probe` first) | `connections:write` |
| `ixora connections remove [name…]` | `DELETE /connections/{ref}` | `connections:delete` |
| `ixora agents apply <manifest> [--connection <source>=<name>] [--yes]` | `POST /manifests:apply` | `components:write`; agent owner or admin for an existing agent |
| `ixora explore -c <connection> <op>` | `POST /connections/{ref}/explore` | one of your connections or an instance connection |
| `ixora secrets set [NAME] [--value-stdin]` | `PUT /secrets/{NAME}` | admin |
| `ixora secrets list` | `GET /secrets` | admin |
| `ixora secrets remove [NAME]` | `DELETE /secrets/{NAME}` | admin |
| `ixora instances add [--agentos-url] [--agentos-key \| --invite [--password-stdin]]` | `POST /auth/login` with `--invite` | anyone |
| `ixora instances info [id]` | `GET /auth/me`, `GET /auth/users` and `GET /connections`, among others | any caller (users list needs admin) |

## In-container commands

Run these inside the API container, which has the database settings and `IXORA_VAULT_KEY_FILE`.

| Command | Effect |
|---|---|
| `python -m auth invite <name> --role <role> [--expires-in-hours 1-720]` | `<role>` is any existing role (`admin`, `member`, or one an admin created). Creates the user as invited, or re-enables an existing one with that role (a disabled user's password is cleared), and prints a one-time code on stdout (messages on stderr). Default lifetime 72 h. Issues an invite code before activation, a reset code after. Used for the first admin without the CLI and for lockout recovery. Exits non-zero on error. |
| `python -m vault generate-key` | Prints one new key line (32 random bytes, unpadded base64url). |
| `python -m vault status` | Prints the active key id, all key ids, and the secret count per key id. |
| `python -m vault rotate` | Re-encrypts every secret sealed with another key under the active key, all or nothing. |

`python -m vault` exits non-zero on error. The rotation procedure is in [vault.md](vault.md).

## Environment variables

[docs/config.md](../config.md) is the canonical environment reference. Values come from the process environment; on a compose deployment, from `.env` and the compose file.

| Name | Default | Effect |
|---|---|---|
| `IXORA_AUTH` | `token` | `token`: every non-public request needs an access JWT or a service-account token. `none`: local development only; every request runs as the built-in admin `local`. |
| `IXORA_ADMIN_TOKEN_SHA256` | unset | SHA-256 (64 hex characters, case-insensitive) of the bootstrap `ixp_` key, registered at boot as principal `admin`'s bootstrap key with no expiry. An empty string counts as unset. |
| `AUTH_RATE_LIMIT` | `100/60` | `<requests>/<seconds>` per client IP on `/auth/login`, `/auth/token`, `/auth/logout`. In memory, per process. |
| `IXORA_AUDIT_RETENTION_DAYS` | `30` | Days (1 to 3650) a row of the decision trail is kept. Pruned at startup and then daily; the change trail is kept. |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | Read by uvicorn. Proxy addresses trusted for the client IP; set it behind a proxy so the rate limit sees real clients. |
| `IXORA_SYSTEM_ID` | unset | JWT audience `ixora:<id>`, else `ixora:default`. Also suffixes built-in agent ids. |
| `IXORA_VAULT_KEY_FILE` | `/data/ixora-vault.key` | The vault keyring file. JWT signing keys are derived from it. |
| `IXORA_MEMBER_TOOLKITS` | `true` | `false`: members cannot add personal toolkits (`403 member_toolkits_disabled`). |
| `IXORA_SCHEDULER` | `true` | Starts the schedule poller. |
| `IXORA_DURABLE_QUEUE` | `true` | agno's durable run queue. A queued background run keeps its submitter as caller. |
| `IXORA_COMPANY` | `true` | Company OS and Ixora Assistant (the team `superagent`). Members read every Company record and change the ones they own. |
| `IXORA_SCHEDULER_BASE_URL` | `http://127.0.0.1:8000` | Loopback URL the poller calls; the internal uvicorn port. |
| `CORS_ORIGINS` | `*` | Allowed origins. `*` echoes any origin with credentials; there are no cookies. |
| `IBMI_MAX_ROWS` | `1000` | Row cap for SQL and YAML tools; caps explore `--limit`. |
| `MCP_TOOL_TIMEOUT_SECONDS` | `30` | Per-request Mapepire deadline for IBM i tool calls. |
| `MAPEPIRE_POOL_MAX_SIZE` | `8` | Jobs per connection pool. |
| `MAPEPIRE_POOL_MIN_IDLE` | `1` | Idle jobs the sweeper keeps per pool. |
| `MAPEPIRE_POOL_IDLE_TIMEOUT_SECONDS` | `300` | Idle time before the sweeper closes a job. |
| `MAPEPIRE_MAX_POOLS` | `32` | Pools kept per process before the least-recently-used idle pool is closed. |
| `PRINT_ENV_ON_LOAD` | `false` | `scripts/entrypoint.sh` prints the environment at boot, masking names containing `KEY`, `TOKEN`, `PASS`, `SECRET` or `URL`. |
| `IXORA_NO_IDENTITY` | unset | CLI side. Suppresses the `<instance> · <user> · <role>` line after table output. |

Refused or ignored:

- `JWT_VERIFICATION_KEY`, `JWT_JWKS_FILE`: in token mode the boot raises and stops (`auth/bootstrap.py`), because agno would trust those keys.
- `OS_SECURITY_KEY`: ignored. AgentOS always runs with `os_security_key=None` (`app/factory.py`).
- As instance-secret names, the vault also refuses the `IXORA_`, `DB_` and `DATABASE_` prefixes, the three names above, the model-provider variables and the proxy and CA variables (`vault/env.py`).

No environment variable sets an IBM i host, user or password. Every IBM i call runs on a stored connection. `DB2i_HOST`, `DB2i_USER` and `DB2i_PASS` are read only by the `tests/live` tier.

### What the release compose file sets

The `api` service sets `IXORA_AUTH=token` explicitly, so `.env` cannot turn auth off. The vault key is generated by the API at `/data/ixora-vault.key` in the `ixora-data` volume.

Host files:

| Path | Holds |
|---|---|
| `~/.ixora/.env` → `SYSTEM_<ID>_AGENTOS_KEY` | The CLI credential per instance (`ixp_` or `agno_pat_`), or a `ref+keyring://` reference to it in the OS keyring when one is available. `<ID>` is the instance id upper-cased with `-` replaced by `_`. |
| `~/.ixora/cache/jwt/` | Cached access JWTs, one file per sign-in key (file `0600`, directory `0700`), reused until 60 s before expiry. |

## Credential formats and lifetimes

Sign-in keys, one-time codes, access JWTs, service-account tokens and passwords: [authentication.md → Credentials](authentication.md#credentials).

## Tables

Source: `db/tables.py`, except `ai.agno_service_accounts` and the `ai.agno_authz_*` tables, which agno owns.

| Table | Key columns and constraints |
|---|---|
| `ixora.principals` | `id` PK, `name` unique, `password_hash`, `activated_at`, `disabled_at`, `created_by` FK principals. Status is derived: disabled, invited (no `activated_at`) or active. No role column: the role is in `ai.agno_authz_grouping`. |
| `ixora.auth_audit` | Identity PK, `at`, `actor` (a name, `container-exec`, `boot`, or NULL), `via` (`sa:<name>` or `__scheduler__`), `action`, `target` (no FK: it outlives the principal), `source_ip`, `credential_id` (a sign-in key or service account id), `detail` JSONB. Sign-ins, code redemptions, user changes and service-account mints and revokes. Kept; agno's two trails are separate (below). |
| `ixora.role_templates` | `role` PK (`admin`, `member`, `scheduler`), `version` (the shipped template version last applied), `applied_at`. |
| `ixora.service_account_roles` | `account_id` PK (an `agno_service_accounts` id; no FK), `role` (the role's name), `updated_at`. An account without a row was minted before roles. |
| `ai.agno_authz_policy`, `ai.agno_authz_grouping`, `ai.agno_authz_roles` | agno-owned role store: each role's scopes as `(resource, action, effect)`, who holds which role (`subject` = principal name, `role` = `role:<name>`), each role's name, description and default flag. |
| `ai.agno_authz_audit` | agno-owned change trail: `actor`, `action` (`role.set_scopes`, `user.assigned`, …), `target`, `before`, `after`, `created_at` (epoch seconds). Kept. |
| `ai.agno_authz_decisions` | agno-owned decision trail: `event_id`, `created_at` (epoch seconds, indexed), `actor`, `action` (`access.allowed`, `access.denied`), `target` (`METHOD /path`, with ` (<reason>)` on a denial), `token_ref`, `required` and `scopes` (JSON; `scopes` is NULL on an allowed row). Pruned past `IXORA_AUDIT_RETENTION_DAYS`. |
| `ai.agno_authz_users` | agno-owned user directory (unused). |
| `ixora.sign_in_keys` | `principal_id` FK, `kind` CHECK `bootstrap`\|`cli`\|`browser`, `label`, `prefix`, `token_hash` unique, `expires_at`, `last_used_at`, `revoked_at`. |
| `ixora.one_time_codes` | `principal_id` FK, `purpose` CHECK `invite`\|`reset`\|`login`, `code_hash` unique, `created_by`, `expires_at` not null, `used_at`. |
| `ai.agno_service_accounts` | agno-owned. `user_id` is the owner's principal name, `scopes` JSONB, times in epoch seconds, `revoked_at`. |
| `ixora.connections` | `type` (`ibmi` or a Toolbox source type), `scope` (`personal` or `instance`), `owner_id` FK, `name`, `agent_id` and `agent_source` (set on an agent-owned connection), `access` (`read_only` or `read_write`), `config` JSONB (the source document with `${NAME}` references), `secret_ids` JSONB, `credential_version` (default 1). The IBM i columns, set only on an `ibmi` row: `host`, `port`, `user_profile`, profile columns, `options` JSONB (always has `access`), `tls_fingerprint`, `password_secret_id` FK vault_secrets. A name is unique once among instance connections and once per owner among personal ones. |
| `ixora.agent_sources` | One row per source of an `ixora/v3` agent: `agent_id`, `source`, `type`, `access`, `connection_id` FK connections, `applied_by`. |
| `ixora.run_overrides` | `run_id` PK, `agent_id`, `overrides` JSONB (source name to connection id), `caller_id` FK principals ON DELETE CASCADE, `created_at`: the connections a person named for one run. |
| `ixora.mcp_tools` | `name` PK, `kind` CHECK `agent`\|`team`, `component_id`, `description` (null: the component's own), `added_by` FK principals. Unique (`kind`, `component_id`). |
| `ixora.vault_secrets` | `owner_id` FK (null = instance scope), `kind`, `name`, `bound` JSONB, `ciphertext`, `key_id`, `alg` (default `A256GCM.1`). Unique (`owner_id`, `kind`, `name`) NULLS NOT DISTINCT. |
| `ixora.vault_audit` | Identity PK, `at`, `secret_id` (no FK; outlives the secret), `action`, `principal`, `agent_id`, `run_id`, `purpose`, `outcome`, `via`. |

## Error ids

ixora refusals are `{"detail", "error_id", …}`. agno's own refusals carry `detail` only.

### Auth

The auth refusals (`authentication_required`, `session_revoked`, `insufficient_scope`, `route_unmapped`, `last_admin` and the rest) are listed in [auth/README.md → Refusals](../../auth/README.md#refusals).

### Connections

| `error_id` | Status | Meaning |
|---|---|---|
| `invalid_connection` | 422 | Bad host, port, user profile, name, fingerprint or JDBC option. |
| `connection_not_found` | 404 | No connection matches the ref. |
| `connection_not_owned` | 403 | The connection belongs to another owner. |
| `connection_name_taken` | 409 | The name is taken in that scope: among the owner's personal connections, or among the instance connections. |
| `connection_managed` | 409 | The connection belongs to an agent's inline source; change it with `ixora agents apply`. |
| `connection_in_use` | 409 | An agent's source uses the connection; the body lists the agents. |
| `signon_failed` | 400 | An IBM i sign-on failed, or the daemon is unreachable. |
| `toolbox_rejected` | 422 | Toolbox did not load a Toolbox connection's document with its secrets; carries Toolbox's text. |
| `certificate_mismatch` | 400 | The daemon's certificate does not match the pin; carries `expected` and `actual`. |
| `rate_limited` | 429 | A sign-on (add, check, update) on hold: two in a row as that profile on that system were rejected, or the caller's own sign-ons are limited; see [connections.md](connections.md#adding-a-connection-trust-on-first-use). Also explore, when the caller has 4 explore requests open ([connections.md](connections.md#exploration)). |
| `credential_unreadable` | 409 | A stored secret does not decrypt (row edited outside ixora, or its key is no longer in the keyring). |
| `vault_unavailable` | 503 | The vault key file is missing or unusable. |
| `admin_required` | 403 | `GET /connections?all=true` without the admin role. |

### Runtime

| `error_id` or code | Status | Meaning |
|---|---|---|
| `not_agent_owner` | 403 | Only the agent's owner or an admin can apply to it, roll it back or set its model. |
| `agent_not_found` | 404 | No such agent, or one the caller cannot see (another caller's draft). |
| `lend_confirmation_required` | 409 | An apply or rollback would put the caller's personal connection on the agent, and the request did not confirm the lend (`--yes`, or the CLI's prompt). |
| `source_connection_gone` | 409 | Run guard: a source's connection was removed. Apply the agent again with another connection. |
| `connection_owner_disabled` | 409 | Run guard: a source runs on a personal or agent-owned connection whose owner is disabled. |
| `override_not_allowed` | 403 | A run names `--connection` for an agent whose manifest does not set `allow_override: true`. |
| `override_people_only` | 403 | A service account or a schedule names a connection for a run. |
| `override_not_supported` | 400 | A background run, a team or workflow run, or a continue names a connection. |
| `override_personal_toolkit` | 409 | A run names a connection for an agent that uses a personal toolkit. |
| `override_connection_gone` | 409 | A connection a run was started with is gone; start the run again. |
| `run_continue_in_progress` | 409 | Another continue of the same agent or team run is executing. On MCP `continue_run`: a tool error with this text. See [architecture.md → Continuing a paused run](../architecture.md#continuing-a-paused-run). |
| `run_running` | 409 | A continue answers requirements of a run whose stored status is `PENDING` or `RUNNING`. When nothing is executing (the process of a background continue stopped), a continue with no answers resumes the run from its stored state: it runs a call stored as confirmed that has no result, and rejects each call still waiting for a confirmation. A run that rode the durable queue resumes on a queue worker, and that continue answers `202` with status `PENDING` when no worker starts it within 30 seconds. |
| `run_continue_limit` | 429 | The caller (with their service accounts) already has 8 continues in flight in this API process (`CLAIMS_PER_PERSON`); carries `Retry-After`. Nothing of the continue ran. On MCP `continue_run`: a tool error with this text. |
| `run_continue_busy` | 503 | The API process holds as many continue claims as it can; carries `Retry-After`. Nothing of the continue ran. On MCP `continue_run`: a tool error with this text. |
| `model_not_in_catalog` | 400 | `PUT /agents/{id}/model` or a run's `model` form field names a model not in the instance catalog, or an eval's model or a suite's judge model is not in it. |
| `tool_args_not_editable` | 400 | `POST /approvals/{id}/resolve` sends `tool_args`: an approval does not change the call's arguments. |
| `model_unavailable` | 400 | The named model cannot be built. |
| `model_not_overridable` | 409 | The agent was built in Studio; its model is part of its definition. |
| `mcp_tool_not_found` | 404 | No published MCP tool of that name. |
| `mcp_tool_exists` | 409 | The agent or team is already published, under the name the message gives. |
| `mcp_tool_name_taken` | 409 | Another published tool or a built-in one has the name. |
| `mcp_tool_name_invalid` | 422 | A tool name is at most 64 letters, digits, `-` and `_`, starting with a letter or `_`. |
| `description_required` | 422 | The agent or team has no description, and the request gave none. |
| `mcp_disabled` | 409 | The app was built without its MCP server. |
| `RUNTIME_CONNECTION_UNAVAILABLE` | tool envelope | The source's connection is gone, its owner is disabled, its password does not decrypt, or the calling agent has no source (an agent that no `ixora/v3` manifest defines). |
| `PREFLIGHT_TOOL_NOT_IN_SCOPE` | tool envelope | The tool is outside the agent's configured toolset scope. |

### Vault

| `error_id` | Status | Meaning |
|---|---|---|
| `invalid_secret_name` | 422 | The name fails `^[A-Z][A-Z0-9_]{1,63}$`, is reserved, or does not end in `_KEY`, `_TOKEN`, `_SECRET` or `_PASSWORD`. |
| `invalid_secret_value` | 422 | The value contains a NUL character, which an environment variable cannot hold. |
| `secret_not_found` | 404 | No instance secret with that name. |
| `rotation_failed` | 409 | A secret failed to decrypt; nothing was re-encrypted. |
| `vault_unavailable` | 503 | The vault key file is missing or unusable. |

## Module map

| Path | Holds |
|---|---|
| `auth/` | Principals, credentials, the JWT issuer, the role store and shipped roles, route policy and scopes, `CallerMiddleware`, the audit sink and decision rows, the `/auth`, `/auth/roles` and `/auth/service-accounts` routes, user removal, `python -m auth`. Layout in [auth/README.md → Module layout](../../auth/README.md#module-layout). |
| `connections/` | The connection service (add, check, update, remove, targets), IBM i sign-on SQL, exploration (IBM i and Toolbox types), the `/connections` routes. |
| `sources/` | An `ixora/v3` agent's sources: the connections they resolve to, inline sources' secrets, lending, and the Toolbox configuration. |
| `runtime/` | Tool-call connection resolution, run overrides, authority checks, the run guard, the `/agents/{id}/runtime`, `/inspect`, `/sources` and `/model` routes. |
| `vault/` | The keyring, sealing and audit, boot checks, instance-secret export, log redaction, the `/secrets` and `/vault` routes, `python -m vault`. |
| `mapepire/` | The Mapepire wire client, certificate probe and pinning, and the per-process job pools. |
| `providers/` | Model providers, whose keys the vault seals as `model.credential`. |
| `toolkits/` | External MCP toolkits, whose header values the vault seals as `toolkit.header`. |
| `app/_instance_secrets.py` | Exports `instance.env` secrets into `os.environ` before any settings module loads. |
| `app/_boot.py` | Boot under an advisory lock: migrate, vault check, auth bootstrap, skill seeding. |
| `app/run_claims.py` | The claim on a run for each continue (an advisory lock keyed on the run id) with `ContinueClaimMiddleware` on the continue routes and `install_continue_claim` on agno's continue service (MCP `continue_run`, A2A). |
| `app/factory.py` | `create_agent_os` and `authorization()`: agno's `Authorization` object (JWT verification keys, audience, admin scope and public paths, the role store, `trust_token_scopes` and the audit sink), with `user_isolation=True` set on `AgentOS` in token mode only. It also builds the `MCPConfig`. |

## Related pages

- [README.md](README.md): the pieces and one request end to end.
- [authentication.md](authentication.md): principals, roles, credentials and the request lifecycle.
- [connections.md](connections.md): the connection lifecycle and resolution.
- [vault.md](vault.md): key placement, rotation, backup and recovery.
- [operations.md](operations.md): step-by-step procedures.
- [security-model.md](security-model.md): guarantees and limits.
- [docs/agent-runtime/README.md](../agent-runtime/README.md) and [docs/agent-runtime/vault.md](../agent-runtime/vault.md): the runtime model and the vault's encryption format.
