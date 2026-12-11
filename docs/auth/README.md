# Auth, connections and the vault

Start here if you deploy, operate or contribute to an Ixora v1 instance. This page names the pieces, shows how they fit, follows one request from the CLI to a database, and points to the file for your task.

## What this covers

- **Auth** decides who can call the API and what each caller may do: people with access JWTs, machines with service-account tokens, and a role for each. Every authenticated request lands on an audit trail that admins read. Package: `auth/`.
- **Connections** decide which database login a tool call runs as: a stored connection that the agent's source names. Packages: `connections/`, `sources/` and `runtime/`.
- **The vault** holds the secrets for both: connection passwords and other source secrets, toolkit header values, model provider keys and instance secrets, plus the key the JWT signing keys derive from. Package: `vault/`.

## The pieces

- **Principal**: a person, stored in `ixora.principals`, with one role. Under `IXORA_AUTH=none` every request runs as the built-in admin `local` (a scheduled run as `__scheduler__`).
- **Role**: a named list of allow-only scopes, held with each person's assignment in agno's role store (`ai.agno_authz_*`). `admin` (locked) and `member` (the default for invites) ship with the platform; an admin creates others. An edit applies on the next request.
- **Sign-in key** (`ixp_…`): a long-lived credential a person gets from `POST /auth/login` and exchanges for access JWTs. When `IXORA_ADMIN_TOKEN_SHA256` is set, `admin` also has a `bootstrap` key with no expiry, registered at boot from it. Stored as SHA-256 in `ixora.sign_in_keys`.
- **One-time code** (`ixc_…`): an invite, a reset or a browser login link. Redeemed at `POST /auth/login`.
- **Access JWT**: a 15-minute HS256 token, issued by `POST /auth/login` and by `POST /auth/token` in exchange for a sign-in key. It is the bearer on every other route.
- **Service account token** (`agno_pat_…`): an agno machine identity a person mints with a role their own role covers. It runs as `sa:<name>` and acts for its owner. Stored in `ai.agno_service_accounts`; its scopes follow its role and its owner's role.
- **Audit trails**: agno's change trail (who changed which role or assignment) and decision trail (the outcome of each authenticated request, with a token reference), in `ai.agno_authz_audit` and `ai.agno_authz_decisions`. Only admins read them: `ixora audit`.
- **Connection**: one stored sign-on to a database, of a type: `ibmi`, or an MCP Toolbox source type such as `postgres`, `mysql` or `sqlite`. It is `personal` (its owner's) or `instance` (added by an admin; every member reads, checks and explores it). An `ibmi` connection holds the host, Mapepire port (default `8076`), user profile, JDBC options (`access` defaults to `read call`) and a pinned TLS certificate fingerprint; another type holds its source document, with `${NAME}` references for its secrets. The password and other secrets are sealed in the vault. Stored in `ixora.connections`.
- **Source**: a named entry in an agent manifest's `sources:` block. It names a stored connection (`connection:`), which resolves for the person who applies the agent to their personal connection of that name, else the instance one; or it holds an inline document, which the apply stores as a connection the agent owns. `ixora agents apply <dir> --connection <source>=<name>` maps a source to a stored connection. The source runs on that connection for every caller and every schedule. Stored in `ixora.agent_sources`.
- **Run override**: when an agent's manifest sets `allow_override: true`, a person who runs it may name another connection of a source's type for that one run (`ixora agents run <agent> '…' --connection <source>=<name>`). The call runs at the narrower of the two connections' access. Stored in `ixora.run_overrides`.
- **Vault**: AES-256-GCM ciphertexts in `ixora.vault_secrets`, an audit row per operation in `ixora.vault_audit`. The keys live in one keyring file, `IXORA_VAULT_KEY_FILE`.

Formats and lifetimes of every credential: [authentication.md → Credentials](authentication.md#credentials).

## Architecture

```text
ixora CLI · carbon-ui · CI
        │  Authorization: Bearer <access JWT | agno_pat_…>
        ▼
agno AuthMiddleware ─────── verifies the JWT (signature, aud ixora:<IXORA_SYSTEM_ID>)
        │                   or the agno_pat_ token; enforces agno's route scopes
        ▼
CallerMiddleware ────────── resolves the Principal from ixora.principals,
        │  auth/caller.py   ixora.sign_in_keys, ai.agno_service_accounts;
        │                   reads the role from agno's store; enforces ixora's
        │                   scope map; refuses unmapped routes to non-admins;
        ▼                   writes the request's row of the decision trail
DefinitionGuard · RunGuard ─ manifest-managed definitions stay read-only;
        │                    runs and schedules whose sources cannot run are refused
        ▼
routes ─▶ IBMiToolkit ─▶ resolve_target ─────────── the source's stored connection,
                          runtime/resolve.py         or the run's override
                               │
                               ▼
                      ConnectionsService.target ─── vault reveal (purpose tool.call),
                          connections/service.py    pool conn:<id>:v<credential_version>
                               │
                               ▼
                      Mapepire wss://host:8076 ──── certificate pin checked after the
                          mapepire/                 TLS handshake, before the upgrade
                               │                    that carries the password
                               ▼
                             IBM i

┌─ vault keyring file (IXORA_VAULT_KEY_FILE) ──────────────────────────────┐
│ line 1 encrypts, every line decrypts: AES-256-GCM secrets in             │
│ ixora.vault_secrets, and HKDF-SHA256 derived HS256 JWT signing keys      │
│ (line 1 signs, every line verifies). There is no separate JWT secret.    │
└──────────────────────────────────────────────────────────────────────────┘
```

The diagram follows an IBM i source. A source of another type runs through the agent's MCP Toolbox child process, which the API starts with the source's secrets from the vault and which connects to the database itself ([toolbox/README.md](../../toolbox/README.md)).

CORS sits outside agno's middleware, so agno's `401` and `403` answers carry CORS headers, and moves outermost when `CORS_ORIGINS=*`. The full middleware order is in [authentication.md → Request lifecycle](authentication.md#request-lifecycle).

## How a request flows

1. `ixora login` posts `/auth/login` with a name and password (or `--invite <ixc_code>`) and stores the returned `ixp_` key as `SYSTEM_<ID>_AGENTOS_KEY`: in the OS keyring when one is available (`~/.ixora/.env` then holds a `ref+keyring://` reference), else in `~/.ixora/.env`.
2. On each command, the CLI exchanges that key at `POST /auth/token` for a 15-minute JWT. It caches the JWT in `~/.ixora/cache/jwt/` (files `0600`) and reuses it until 60 seconds before expiry. An `agno_pat_` token is sent as the bearer as is.
3. agno's `AuthMiddleware` verifies the signature, the audience `ixora:<IXORA_SYSTEM_ID>` (`ixora:default` when unset) and agno's route scopes.
4. `CallerMiddleware` resolves the principal from the database:
   - For a JWT, the sign-in key `sid` must be unrevoked and unexpired and its principal enabled (else `401 session_revoked`), and the role must match the JWT's (else `401 session_stale`).
   - For a service account, the account must be live, its owner enabled, and the owner's role and the account's own role must still hold every scope the account carries.
   - It reads a person's role from agno's role store and checks ixora's scope map against that role's scopes (`403 insufficient_scope`), and refuses unmapped routes to non-admins (`403 route_unmapped`). A database error returns `503 auth_unavailable`.
   - When the response starts, it writes the request's row of the decision trail.
5. `RunGuardMiddleware` refuses a run, a continue and a schedule of an agent whose version cannot run, before agno loads it, for example for a source whose connection was removed (`409 source_connection_gone`), a disabled owner's connection (`409 connection_owner_disabled`), or a code-defined team while no `ibmi-agent` is applied (`409 connection_required`). Details: [connections.md → Run guard](connections.md#run-guard).
6. On each IBM i tool call, the tool's source resolves to the connection the apply stored for it, or to the connection a person named for this run when the manifest allows an override. Details: [connections.md → How a tool call picks a connection](connections.md#how-a-tool-call-picks-a-connection).
7. On a cache miss, the connection's password is revealed from the vault with purpose `tool.call` (one audit row), and a pooled Mapepire job runs the SQL. The statement gate follows the connection's `access`, except on `run_tool`, which runs only one SELECT, WITH or VALUES statement on every connection.
8. The tool envelope records `meta.ran_as` (`USER@SYSTEM`), `meta.connection` (the connection name) and `meta.via` (`agent`, or `override` for a run override).

Every check in steps 3 to 5, with its refusal: [authentication.md → Request lifecycle](authentication.md#request-lifecycle).

## Modes

`IXORA_AUTH` is the only auth switch.

| `IXORA_AUTH` | Who the caller is | Which routes work | When to use |
|---|---|---|---|
| `token` (default) | The person behind the JWT, a service account's owner acting as `sa:<name>`, or a schedule's owner acting as `__scheduler__` | Public paths without a credential; every other route with a credential and the route's scopes (routes no policy covers: admins only) | Every deployment. The release compose file sets it explicitly, so `.env` cannot turn it off. |
| `none` | The built-in admin `local` (a scheduled run: `__scheduler__`) | All routes, except the credential routes, which answer `409 auth_disabled` ([list](authentication.md#ixora_authnone)) | Local development only |

## Map of this folder

| File | Read it when |
|---|---|
| [authentication.md](authentication.md) | You need the model: principals, roles, credentials, lifetimes and the checks each request passes. |
| [connections.md](connections.md) | You add, check, update, re-trust or remove a connection, or need to know which connection a tool call picked. |
| [vault.md](vault.md) | You decide where the key file lives, rotate it, back it up, or respond to a compromise. |
| [operations.md](operations.md) | You perform an access task: get the first admin, invite a user, manage roles, mint a service account, connect an MCP client, add a connection and use it in an agent, read the audit trail, offboard a user, recover a lockout. |
| [security-model.md](security-model.md) | You need what each layer guarantees, what it does not, and its known limits. |
| [reference.md](reference.md) | You look up a route, env var, table, error id or CLI command. |

## Other references

- [auth/README.md](../../auth/README.md): the auth module reference, with the full refusal table and module layout.
- [docs/agent-runtime/README.md](../agent-runtime/README.md): the runtime model, connection resolution, exploration, runs and schedules, and the command table.
- [docs/agent-runtime/vault.md](../agent-runtime/vault.md): vault internals, encryption format and threat model.
- [docs/agent-runtime/DECISIONS.md](../agent-runtime/DECISIONS.md): why each rule exists.
- [docs/config.md](../config.md): environment variables (Authentication, Vault, IBM i (Mapepire), Release compose).
- [docs/docker-guide.md](../docker-guide.md#auth): first-admin walkthrough for the repo's compose stack.
- [docs/architecture.md](../architecture.md#authentication): middleware order and calling the HTTP API.
- `ixora-cli` repo, `docs/runtime/access.md`, `roles.md`, `audit.md`, `mcp.md` and `connections.md`: per-command CLI reference.

## Coming from the 0.x preview

| 0.x preview | v1 |
|---|---|
| `AUTH_ENABLED` | `IXORA_AUTH=token\|none`, `token` by default |
| `ixr_` API keys, `AUTH_MASTER_KEY`, `uv run apikeys`, `/auth/keys` | People: password, `ixp_` sign-in key and JWT (`ixora login`, `ixora users`). Machines: `agno_pat_` service accounts (`ixora sa`) |
| `IXORA_LOCAL_SINGLE_USER` | `IXORA_AUTH=none`, or a bootstrap key you set (`IXORA_ADMIN_TOKEN_SHA256`) |
| `uv run setup-auth`, `compose.auth.yaml`, Fernet `AUTH_ENCRYPTION_KEY` | Nothing to set up: the vault key file is generated on first boot of an empty vault, and JWT keys derive from it |
| `MCP_AUTH_MODE`, `DB2i_HOST/USER/PASS`, `IBMI_AUTH_*`, `MCP_UPSTREAM_URL`, MCP token exchange | Stored connections that an agent's sources name; no MCP server for IBM i |
| `uv run connections`, `/auth/connections` | `ixora connections` over `/connections` (`PATCH`, `/check`, `/explore`, `?all=true`) |
| `api_keys` and `system_connections` tables | Not read. `ixora.principals`, `ixora.sign_in_keys`, `ixora.one_time_codes`, `ixora.connections`, `ixora.agent_sources` and `ixora.vault_secrets` replace them ([reference.md → Tables](reference.md#tables)) |
| `X-System-Connection`, `X-MCP-Auth-Status` headers | The connection each manifest source names, or `--connection` on apply; envelope `meta.ran_as`, `meta.connection`, `meta.via` |
| `OS_SECURITY_KEY`, `NEXT_PUBLIC_OS_SECURITY_KEY` | Ignored; the UI signs in with a password, a code or `ixora ui` |
| `IXORA_MEMORY_SCOPE` | agno user isolation by principal name or `sa:<name>` |
| `system-ui` | Not deployed |

There is no migration path ([DECISIONS.md](../agent-runtime/DECISIONS.md) row 1). Nothing stored under the preview carries over. To replace a preview stack with a v1 instance, follow [release-notes/v1.md](../release-notes/v1.md). On a v1 instance:

1. Get the first admin ([operations.md → Get the first admin](operations.md#get-the-first-admin)).
2. Invite each person again with `ixora users invite`.
3. Replace each `ixr_` API key with a service account (`ixora sa create`) and update the client that used it.
4. Have each person add their connections again with `ixora connections add`, then apply the agents that need them with those connections ([operations.md → Add a connection and use it in an agent](operations.md#add-a-connection-and-use-it-in-an-agent)).
