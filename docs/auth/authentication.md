# Authentication and authorization

This page explains who can call an ixora instance and what each caller may do:
principals, roles, credentials, and the checks every request passes. It is for
operators deciding how people and machines reach an instance, and for
contributors changing `auth/` or adding routes. The overview of the whole
access model is in [README.md](README.md).

The refusal table, the `/auth` route table and the module layout are
in [auth/README.md](../../auth/README.md). Procedures (invite a user, mint a
service account, recover a lockout) are in [operations.md](operations.md).
Lookup tables are in [reference.md](reference.md). What each layer guarantees
is in [security-model.md](security-model.md).

One setting selects the mode, `IXORA_AUTH`:

- `token` (default): every request except the [public routes](#route-policy)
  needs a credential. Everything below describes this mode unless it says
  otherwise.
- `none`: local development only. See [`IXORA_AUTH=none`](#ixora_authnone).

## Principals

A principal is a person, stored in `ixora.principals`.

- **Name.** Matches `[a-z0-9][a-z0-9._-]{0,63}`: 1 to 64 characters, starting
  with a letter or digit. The name `local` is reserved for the built-in
  principal of `IXORA_AUTH=none`.
- **Role.** `admin` or `member`, enforced by the check constraint
  `principals_role_check`.
- **Status.** Derived, not stored:
  - `disabled` when `disabled_at` is set;
  - otherwise `invited` while `activated_at` is null (no password set yet);
  - otherwise `active`.

agno sees a different identity, its `user_id`, which keys sessions, memories,
traces and the other per-user rows:

| Caller | agno `user_id` |
|---|---|
| A person signed in with an access JWT | the principal's name, for example `devuser` |
| A service account | `sa:<name>`, for example `sa:nightly-report` |
| A scheduled run | `__scheduler__` |

ixora resolves every request to a `Principal` (`auth/principals.py`). The
principal is the person. For a service account it is the account's owner; for
a scheduled run it is the schedule's owner, or the built-in `__scheduler__`
principal when the run names no owner.

- `Principal.via` names what acts for the person: `sa:<name>` for a service
  account, `__scheduler__` for a scheduled run, `None` for the person
  themselves.
- `Principal.credential_id` is the sign-in key id (the JWT's `sid`) or the
  service-account id.
- `Principal.is_admin` comes from the request's scopes (whether they include
  `agent_os:admin`), not from the role. An admin's service account minted
  without `agent_os:admin` has no admin reach.

## Roles are scope bundles

A role is a fixed list of agno scopes, defined in `ROLE_SCOPES` in
`auth/scopes.py`. An access JWT carries the list of the user's role at issue
time.

- **`admin`** holds `agent_os:admin`, which covers every scope.
- **`member`** holds:
  - `config:read`;
  - `agents:read`, `agents:run`, `agents:delete` (archive; the handler allows
    only the agent's owner or an admin);
  - `teams:read`, `teams:run`, `workflows:read`, `workflows:run`;
  - their own sessions, memories and schedules: read, write, delete;
  - `approvals:read`, `approvals:write`;
  - `traces:read`, `metrics:read`;
  - `components:read`, `components:write`, `components:delete`;
  - knowledge, learnings and evals: read, write, delete;
  - `service_accounts:read`, `service_accounts:write`,
    `service_accounts:delete`;
  - `connections:read`, `connections:write`, `connections:delete`,
    `connections:run` (exploration);
  - skills and toolkits: read, write, delete.

Members do not hold:

- `users:*` (the `/auth/users` routes);
- `vault:*` (`/secrets`, `/vault/status`, `/vault/rotate`);
- `config:write` (the model catalog writes, the default model writes, and
  every `/model-providers` route, `GET` included);
- `registry:read`, `metrics:write`;
- `approvals:delete`, `teams:delete`, `workflows:delete`;
- agent, team and workflow writes through agno's own routes.

Per-resource scopes such as `agents:order-status:run` are honoured. A scope
over a route's own agent, team or workflow is checked for that one resource
(`missing_scopes` and `holds` in `auth/scopes.py`, which copy agno's rule).

`GET /auth/scopes` (`ixora sa scopes`) returns the live matrix: for each
resource and each action some route requires, the scope, whether granting it
is privileged, and whether the caller holds it.

## Credentials

| Credential | Format | Lifetime | Used at |
|---|---|---|---|
| Sign-in key | `ixp_…` | `bootstrap`: no expiry; `cli`: 90 days; `browser`: 7 days | `POST /auth/token`, `POST /auth/logout` |
| One-time code | `ixc_…` | invite 72 h, reset 24 h by default (1 to 720 h per call; `python -m auth invite` defaults to 72 h for both); login link 60 s | `POST /auth/login` |
| Access JWT | HS256; claims `sub`, `scopes`, `role`, `sid`, `aud`, `iat`, `exp` | 900 s (15 minutes) | every non-public route |
| Service-account token | agno's `agno_pat_…` | set at mint: `ixora sa create` defaults to 90 days, accepts 1 to 3650 days, or `--never-expires` | every non-public route |

- A sign-in key or code is the prefix, 32 random bytes as 43 base62
  characters, and a 6-character base62 CRC32 checksum. A malformed or mistyped
  value is refused before any database lookup.
- Only the SHA-256 hex of a key or code is stored (`sign_in_keys.token_hash`,
  `one_time_codes.code_hash`). The plaintext is returned once.
- A sign-in key's display prefix is its first 12 characters; a bootstrap key's
  is just `ixp_`, because the server only ever sees its hash. `ixora whoami`
  and `GET /auth/me` show it.
- Issuing an invite or reset code voids the principal's earlier unused invite
  and reset codes.
- A sign-in key is never sent to other routes. Clients exchange it for an
  access JWT; the `ixora` CLI caches the JWT until shortly before it expires.
- There are no cookies. Every credential travels in the `Authorization`
  header.

## Signing in

`POST /auth/login` is public and rate limited.

1. The client sends either `{name, password}` or `{code, password?}`, plus
   `client` (`cli`, the default, or `browser`) and an optional `label` (1 to 64
   characters; defaults to the client kind). Extra fields are refused.
2. With a name and password, the server checks the password. A wrong password,
   an unknown user, a disabled user and a user with no password all return the
   same `401 invalid_credentials`, after the same PBKDF2 work: a dummy hash is
   checked when there is no real one.
3. With a code, the server checks that it is well formed, unused, unexpired and
   that its user is enabled; otherwise `400 invalid_code`.
   - An invite or reset code needs a password. Without one the answer is
     `400 password_required` (carrying `name`, `role` and `purpose`) and the
     code stays unused, so the client can prompt and retry.
   - Redeeming it sets the password and sets `activated_at` if it was null.
   - A reset code also revokes every sign-in key the user holds.
   - A login code needs no password.
4. The server creates a sign-in key of kind `cli` or `browser` and returns
   `access_token`, `token_type` (`bearer`), `expires_in` (900), `user`
   (`{name, role}`), and the plaintext `sign_in_key` with `sign_in_key_id` and
   `sign_in_key_expires_at`.

Passwords are hashed with PBKDF2-HMAC-SHA256, 600,000 iterations and a 16-byte
random salt, stored as `pbkdf2_sha256$<iterations>$<salt>$<hash>`
(`auth/passwords.py`). A password must be 12 to 1024 characters; otherwise
`400 weak_password`.

The other sign-in routes:

- **`POST /auth/token`** (public, rate limited) takes
  `Authorization: Bearer ixp_…` and returns a new 15-minute JWT with the user's
  current role and scopes. A key that is malformed, unknown, revoked or
  expired, or whose user is disabled, returns `401 invalid_credentials`. The
  key's `last_used_at` is updated at most once every 5 minutes.
- **`POST /auth/logout`** (public, rate limited) revokes the bearer sign-in key
  and returns `204`. It is idempotent and does nothing for an unknown key.
- **`POST /auth/login-links`** (any authenticated caller) issues a 60-second
  `login` code for a browser sign-in; `ixora ui` uses it. Only people may call
  it: a service account or scheduled run gets `403 people_only`.

## JWT signing

- The signing keys are HKDF-SHA256 derivations (info `ixora-jwt-hs256-v1`) of
  each line of the vault keyring (`IXORA_VAULT_KEY_FILE`). The first line's key
  signs; every line's key verifies. The keys are read once and cached per
  process, so a keyring change takes effect on restart (`auth/issuer.py`).
- The audience is `ixora:<IXORA_SYSTEM_ID>`, or `ixora:default` when
  `IXORA_SYSTEM_ID` is unset. agno verifies it.
- There is no separate JWT secret. In token mode the boot stops with an error
  if `JWT_VERIFICATION_KEY` or `JWT_JWKS_FILE` is set, because agno would trust
  a key in either variable. `OS_SECURITY_KEY` is ignored: the app passes
  `os_security_key=None` to agno in every mode.

What adding, rotating or removing a keyring line does to live JWTs:
[vault.md](vault.md).

## Request lifecycle

The middleware order in `app.main`, outermost first:

1. MCP routing
2. trailing slash
3. agno `AuthMiddleware`: verifies the JWT or service-account token, enforces
   agno's route scope map, and turns on user isolation
4. CORS
5. `CallerMiddleware` (`auth/caller.py`): resolves the principal and enforces
   ixora's route policy
6. `DefinitionGuardMiddleware`
7. `RunGuardMiddleware`
8. routes

With `CORS_ORIGINS=*`, the wildcard CORS middleware is moved outermost
(`app/cors.py`).

In token mode `CallerMiddleware` does this for each request:

1. Passes WebSocket traffic, `OPTIONS` requests and public routes through
   without resolving a principal. agno authenticates WebSockets in-band (see
   [auth/README.md](../../auth/README.md#websockets)).
2. Returns `401 authentication_required` if agno did not authenticate the
   request. The next step re-checks the credential in the database rather
   than relying on agno's `request.state.authenticated` alone.
3. Resolves the principal in a threadpool. Any `SQLAlchemyError` returns
   `503 auth_unavailable`: the request is refused, not let through. The path
   depends on the credential agno verified:
   - **Scheduled run** (agno `user_id` is `__scheduler__`). The
     `X-Schedule-Owner` header names the owner: a person who is not disabled
     (an invited person counts), or a service account that is unrevoked and
     unexpired and whose owner is enabled. Otherwise
     `401 schedule_owner_inactive`. The principal is that person (for a
     service account, its owner) with
     `is_admin=False` and `via="__scheduler__"`. With no header, the run
     executes as the built-in `__scheduler__` principal. IBM i tool calls in a
     scheduled run use bindings only, never a default connection.
   - **Service-account token.** The account must be unrevoked and unexpired
     (`401 invalid_token`). Its owner must exist and be enabled
     (`401 service_account_owner_disabled`). Every scope the account carries
     must still be held by the owner's current role
     (`401 service_account_exceeds_owner`). The principal is the owner with
     `via="sa:<name>"`.
   - **Access JWT.** One join query checks that the sign-in key `sid` belongs
     to `sub`, is unrevoked and unexpired, and that the principal is enabled;
     otherwise `401 session_revoked`. If the JWT's `role` claim differs from
     the current role, `401 session_stale`: the client exchanges its sign-in
     key again.
4. For a route in ixora's scope map, checks the scopes:
   `403 insufficient_scope` if one is missing.
5. For an unmapped route, refuses every non-admin with `403 route_unmapped`.
6. Reads the body of two routes:
   - `POST /service-accounts`: only people mint (`403 people_only`), and a name
     another owner has ever held is refused (`409 service_account_name_taken`).
   - A non-admin's `POST /learnings` whose body has no `user_id` gets the
     caller's agno `user_id` (see [Ownership](#ownership-and-isolation)).

The result is `request.state.principal` and the context variable
`auth.context.current_principal`, set for the life of the request. Code without
a `Request` reads the context variable. Routes take the FastAPI dependency
`auth.dependencies.current_principal`, which returns
`401 authentication_required` when no principal is set.

## Route policy

Every route has exactly one policy, looked up in this order
(`route_policy` in `auth/scopes.py`):

1. **Public.** No credential. ixora's `PUBLIC_PATHS`: `/auth/login`,
   `/auth/token`, `/auth/logout`, `/healthz`, `/favicon.ico` (passed to agno as
   `excluded_route_paths`). agno's own public paths (`AGNO_PUBLIC_PATHS`): `/`,
   `/health`, `/info`, `/docs`, `/redoc`, `/openapi.json`,
   `/docs/oauth2-redirect`, and the MCP server card path.
2. **ixora** (`IXORA_SCOPE_MAPPINGS`). `CallerMiddleware` checks these scopes,
   because agno's `AuthorizationConfig` takes no extra mappings. It covers
   connections, bindings, the model override, versions, manifests, toolsets,
   skills, toolkits, model providers and the catalog writes, the vault, users,
   and agno routes that agno's own map leaves out:
   - agent, team and workflow run resume, and agent and team session fork
     (`agents:run`, `teams:run`, `workflows:run`);
   - `POST /knowledge/content/*/refresh` (`knowledge:write`);
   - `/queue` and `/queue/*` on every method, admin only (`agent_os:admin`).
3. **agno.** agno's default map merged with the A2A interface's map. agno's
   `AuthMiddleware` has already checked these.
4. **Any caller.** Authenticated, no scope: `GET /auth/me`, `GET /auth/scopes`,
   `POST /auth/login-links`, and every method on `/mcp` and `/mcp/*`. Each MCP
   tool checks the scope of the REST route it stands for.
5. **Unmapped.** Admins only.

Paths are matched relative to the AgentOS mount (`/agents`, never
`/full/agents`), with agno's rules: an exact `METHOD /path` key first, then
fnmatch patterns in insertion order, where `*` also matches `/`.

**Adding a route.** Give it an entry in `IXORA_SCOPE_MAPPINGS` unless agno's
map, the public list or the any-caller list already covers it. Without one,
members get `403 route_unmapped`. `tests/http/test_route_scopes.py` fails for a
route with no policy.

## Ownership and isolation

- agno runs with `user_isolation=True`. It scopes sessions, memories, traces,
  schedules, approvals, components, knowledge, learnings, evals and service
  accounts to the caller's agno `user_id`. Callers holding `agent_os:admin` see
  everything.
- A service account's own sessions, memories and traces are keyed by
  `sa:<name>`. On IBM i it acts for its owner: the owner's connections and
  default connection. A binding that allows override keeps its own connection
  for a service account; only a person's own runs switch to their default.
- A non-admin's `POST /learnings` without a `user_id` is stamped with the
  caller's agno `user_id` (the name, or `sa:<name>`), so a member never creates
  a shared learning.
- Handler-level owner rules (apply, rollback, archive, model and bindings) live
  in their routers: [Owners and models](../agent-runtime/README.md#owners-and-models).

## `IXORA_AUTH=none`

Local development only.

- agno's `AuthMiddleware` is not installed, unless `JWT_VERIFICATION_KEY` or
  `JWT_JWKS_FILE` is set: agno reads those itself, and the boot refuses them
  only in token mode. `CallerMiddleware` marks every request authenticated
  with `agent_os:admin` and resolves it to `LOCAL_PRINCIPAL` (`local`, role `admin`, id `UUID(int=1)`).
- A request carrying agno's internal scheduler token resolves to the
  `__scheduler__` principal with agno's internal service scopes instead.
- These routes answer `409 auth_disabled`: `/auth/login`, `/auth/token`,
  `/auth/logout`, `/auth/login-links`, `/auth/users` and `/auth/users/*`, and
  `POST` or `DELETE` on `/service-accounts*`.
- The boot inserts the `local` principal row with its fixed id and logs a
  warning.

## Multi-instance server

In `app.multi_main`, each mounted instance has its own agno `AuthMiddleware`
and `CallerMiddleware`. The parent app has CORS only; its `/healthz`,
`/instances` and `/` answer without a credential. `CallerMiddleware` re-reads a
service account from the database on every HTTP request, so a revoked account
is refused at once on every instance. The exception, `ixora sa rotate`, is in
[security-model.md → Known limits](security-model.md#known-limits). Details:
[instances.md](../instances.md#auth-and-shared-state).

## Rate limiting

- `/auth/login`, `/auth/token` and `/auth/logout` are limited per client IP by
  `AUTH_RATE_LIMIT`, `<requests>/<seconds>` (default `100/60`), as a sliding
  window. Over the limit they return `429 rate_limited` with
  `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset` and
  `Retry-After`.
- Failed password sign-ins are counted per user name. After 10
  `invalid_credentials` failures in 15 minutes, that name gets
  `429 rate_limited` until fewer than 10 failures remain in the window. Only
  failures count.
- The limiter is in memory and per process, and resets on restart. It is abuse
  prevention, not a security guarantee.
- The limiter keys on `request.client.host`. Behind a proxy, set
  `FORWARDED_ALLOW_IPS` (read by uvicorn) so that address is the real client,
  not the proxy ([config.md](../config.md#authentication)).
