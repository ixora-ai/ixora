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
- **Role.** One role, held in agno's role store, not in `ixora.principals`
  ([Roles](#roles)).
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
principal when the run names no owner. A request with no owner may not run or
continue a stored agent, team or workflow (`403 run_owner_required`); agno's other
internal calls, such as the automation tick, still run as `__scheduler__`.

- `Principal.via` names what acts for the person: `sa:<name>` for a service
  account, `__scheduler__` for a scheduled run, `None` for the person
  themselves.
- `Principal.credential_id` is the sign-in key id (the JWT's `sid`) or the
  service-account id.
- `Principal.is_admin` comes from the request's scopes (whether they include
  `agent_os:admin`), not from the role. An admin's service account minted
  without `agent_os:admin` has no admin reach.

## Roles

A role is a named list of allow-only agno scopes, held in agno's role store
(`agno.os.authz`, tables `ai.agno_authz_*` in the main database;
`auth/roles.py`). The store also holds which role each person has: one role
per person.

- **Live.** agno's gate and ixora's caller middleware read the store on every
  request (one or two indexed reads for a non-admin), so a role edit or a
  role change applies on the next request. An access JWT carries the role's
  name, not its scopes.
- **Slugs.** A role named `ops` is stored as `role:ops`. agno keeps subjects
  and roles in one namespace, and the bootstrap principal is named `admin`;
  a principal name never holds a colon, so no person and role collide.
- **Writes.** Only ixora's routes and boot write roles and assignments, after
  ixora's guards (the last-admin guard, `role_not_found`). agno's `/authz` API
  is mounted read-only: an admin may read it, and every write gets
  `403 authz_read_only`.
- **Admin-only scopes.** `agent_os:admin`, `users:write`, `users:delete`,
  `config:write`, `vault:write` and `vault:delete` belong to the `admin` role
  alone. Each is admin-equivalent.
- **Shipped roles.** `admin` and `member` come from templates in
  `auth/roles.py`, each with a template version. The boot creates them on a
  new database and records the version in `ixora.role_templates`. A later
  template version adds only the scopes it adds; an admin's removals stay.
  Each role the boot creates or widens logs one INFO line:
  `Role member: applied template version 3, added <scopes>`. A boot that
  changes no role logs none.

The shipped roles:

- **`admin`** holds `agent_os:admin`, which covers every scope. It is locked.
- **`member`** is the default role for invites. It holds:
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
  - skills and toolkits: read, write, delete;
  - Company OS: `company:read`, `goals:read`, `sources:read`,
    `routines:read`, `projects:read`, `tasks:read`, `wiki:read`,
    `decisions:read` (template version 2); `:write` and `:delete` on
    `goals`, `sources`, `routines`, `projects` and `tasks`, and
    `wiki:write` (template version 3). A member changes only the Company
    records they own ([auth/README.md](../../auth/README.md#company-os-and-ixora-assistant));
  - agno's built-in components, each by name (template version 4):
    `teams:superagent:read` and `:run` (Ixora Assistant),
    `agents:platform-builder:read` and `:run`, `agents:miniagent:read` and
    `:run`. Since agno 3.3 `agents:run` and `teams:run` do not reach a
    built-in component. At upgrade the boot adds each of these only while
    the role holds the scope for the whole type: a `member` role an admin
    took `teams:run` from does not get `teams:superagent:run`.
    A custom role is not changed at upgrade: the boot
    log names each role without these scopes, and
    `ixora roles edit <role> --add <scope>` adds them;
  - `registry:read` and `metrics:write` (template version 5).
    `registry:read` lets os.agno.com Studio's builder and Platform Builder
    list the registry's tools, models and knowledge bases (`GET /registry`),
    which shows no URL or key. `metrics:write` refreshes the metrics;
  - `findings:read` (template version 6). A member reads the Findings that
    Routines and agents reported. Acknowledging one needs `findings:write`,
    which only an admin holds.

Members do not hold:

- `users:*` (the `/auth/users` routes);
- `vault:*` (`/secrets`, `/vault/status`, `/vault/rotate`);
- `config:write` (the model catalog writes, the default model writes, and
  every `/model-providers` route, `GET` included);
- `approvals:delete`;
- `agents:write`, `teams:write`, `teams:delete`, `workflows:write` and
  `workflows:delete`. Studio builds agents, teams and workflows through
  `/components`, which members hold; agno serves no create, edit or delete
  route under `/agents`, `/teams` or `/workflows`. `teams:write` guards only
  `PATCH /teams/{id}/model`, which switches a code-defined team's model for
  every caller (the instance ships no code-defined team);
- `company:write` and `decisions:write`. These Company records have no
  owner to check
  ([auth/README.md](../../auth/README.md#company-os-and-ixora-assistant)).

Per-resource scopes such as `agents:order-status:run` are honoured. A scope
over a route's own agent, team or workflow is checked for that one resource
(`missing_scopes` and `holds` in `auth/scopes.py`, which copy agno's rule).
`tests/integration/test_role_gate_drift.py` pins that ixora's check on a role's
scopes decides as agno's role engine does.

A team run is also checked per member: a run or a continue of a team needs
`agents:<id>:run` for every stored agent it runs, as well as the team's own run
scope (`403 member_run_denied`, `runtime/guard.py`), and a stored workflow
needs it for the stored agents its steps run. The run guard checks this when
agno starts the run, so the REST routes, the run queue (background runs,
schedules, Company Tasks), `/mcp`, A2A and Ixora Assistant all pass it. A
queued run is checked against the scopes of the user or service account it
belongs to, and a run whose caller scopes cannot be found is refused. A schedule
with no owner may not run a stored agent, team or workflow (`403 run_owner_required`).
See [teams.md](../teams.md#runs).

`GET /auth/scopes` returns the live matrix: for each resource and each action
some route requires, the scope, whether granting it is privileged, whether it
belongs to the admin role only (`reserved`), and whether the caller holds it
(for a person, through their role).

## Credentials

| Credential | Format | Lifetime | Used at |
|---|---|---|---|
| Sign-in key | `ixp_…` | `bootstrap`: no expiry; `cli`: 90 days; `browser`: 7 days | `POST /auth/token`, `POST /auth/logout` |
| One-time code | `ixc_…` | invite 72 h, reset 24 h by default (1 to 720 h per call; `python -m auth invite` defaults to 72 h for both); login link 60 s | `POST /auth/login` |
| Access JWT | HS256; claims `sub`, `scopes`, `role`, `sid`, `jti`, `aud`, `iat`, `exp` ([JWT claims](#jwt-claims)) | 900 s (15 minutes) | every non-public route |
| Service-account token | agno's `agno_pat_…`, holding a role | set at mint: `ixora sa create <name> --role <role>` defaults to 90 days, accepts 1 to 3650 days, or `--never-expires` (a member's: at most 90 days) | every non-public route |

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

`POST /auth/login` is public and rate limited. Its body may hold 16 KiB; a larger one is refused with `413 request_too_large` before it is read, so before the rate limit counts it.

1. The client sends either `{name, password}` or `{code, password?}`, plus
   `client` (`cli`, the default, or `browser`) and an optional `label` (1 to 64
   characters, no control characters; defaults to the client kind). Extra fields are refused.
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
   - A reset code also revokes every sign-in key and service account the user
     holds.
   - A login code needs no password.
4. A user who holds no role gets `403 no_role` and no key; a code stays unused.
5. The server creates a sign-in key of kind `cli` or `browser` and returns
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
  current role. A key that is malformed, unknown, revoked or expired, or whose
  user is disabled, returns `401 invalid_credentials`; a user who holds no role
  gets `403 no_role`. The key's `last_used_at` is updated at most once every 5
  minutes.
- **`POST /auth/logout`** (public, rate limited) revokes the bearer sign-in key
  and returns `204`. It is idempotent and does nothing for an unknown key.
- **`POST /auth/login-links`** (any authenticated caller) issues a 60-second
  `login` code for a browser sign-in; `ixora ui` uses it. Only people may call
  it: a service account or scheduled run gets `403 people_only`.

## JWT claims

`sub` is the principal's name, `role` the name of their role at issue time,
`sid` the sign-in key the JWT was exchanged for, `jti` a unique id for this
token, and `aud` the instance audience. `jti` is `<sid>.<12 hex>`: agno records
it as the token reference of each row of the decision trail, and its first 36
characters are the sign-in key id that `ixora.auth_audit.credential_id`
records at sign-in, so a row links back to the sign-in. `scopes` is
`["agent_os:admin"]` for an admin and empty for everyone else:

- agno ORs a token's scopes with the caller's role (`trust_token_scopes`), so
  a non-admin token carries none and the role decides.
- agno's admin detection (cross-user reads, user isolation) reads the token
  scope, so an admin's token carries `agent_os:admin`.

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

1. `UnreachedRecorder` (`auth/decisions.py`): writes the decision-trail row
   for a `401` or `403` that agno answers itself for the scheduler
2. CORS
3. MCP routing
4. trailing slash
5. agno `RunAuthorizationMiddleware`: keeps streamed runs, background tasks
   and WebSockets inside the caller's authorization
6. agno `AuthMiddleware`: verifies the JWT or service-account token, enforces
   agno's route scope map (`app.state.scope_mappings`) on the token's scopes
   or the caller's role, and turns on user isolation
7. `CallerMiddleware` (`auth/caller.py`): resolves the principal and enforces
   ixora's route policy
8. `KnowledgeUrlGuardMiddleware`
9. `DefinitionGuardMiddleware`
10. `RunGuardMiddleware`
11. GZip
12. routes

CORS is always outside agno's middleware, so a `401` or `403` from agno's
auth carries the CORS headers. With `CORS_ORIGINS=*`, or under
`IXORA_AUTH=none`, `restore_cors` re-installs it outside `UnreachedRecorder`
too (`app/cors.py`).

In token mode `CallerMiddleware` does this for each request:

1. Refuses every method other than GET, HEAD and OPTIONS
   on `/authz` and `/authz/*` with `403 authz_read_only`, agno's own mint,
   `POST /service-accounts`, with `403 service_account_mint_moved`, and
   agno's other writes to an account, except its revoke, with
   `403 service_account_write_refused`, for every caller.
2. Refuses WebSocket upgrades (close code 1008; see
   [auth/README.md](../../auth/README.md#websockets)), and passes `OPTIONS`
   requests and public routes through without resolving a principal.
3. Returns `401 authentication_required` if agno did not authenticate the
   request. The next step re-checks the credential in the database rather
   than relying on agno's `request.state.authenticated` alone.
4. Resolves the principal in a threadpool. Any `SQLAlchemyError` returns
   `503 auth_unavailable`: the request is refused, not let through. A person
   with two role assignments (only a direct database edit) is refused this
   way. The path depends on the credential agno verified:
   - **Scheduled run** (agno `user_id` is `__scheduler__`). The scheduler
     sends the request with the token of its own service account,
     `scheduler-worker`, and agno's gate checks it against that account's
     locked role `scheduler`; ixora's route policy then checks the owner's
     scopes, not the request's. The `X-Schedule-Owner` header names the owner: a person who is not disabled
     (an invited person counts), or a service account that is unrevoked and
     unexpired and whose owner is enabled. Otherwise
     `401 schedule_owner_inactive`. The owner must still hold the route's
     scopes, a person through their role and a service account through its
     stored scopes within its roles (`403 schedule_owner_denied`; agno
     re-checks only an owner who holds a stored role, on a schedule that
     saved no authority). The principal is
     that person (for a service account, its owner) with
     `is_admin=False` and `via="__scheduler__"`. With no header, the run
     executes as the built-in `__scheduler__` principal. Tool calls in a
     scheduled run use the connections the agent's sources name. Company
     Routines, the start of an accepted Task by Company's automation tick
     (`POST /company/tasks/{id}/runs`, as the accepter, who needs
     `tasks:write` and `wiki:read`), and every Task's run take this path.
   - **Service-account token.** The account must be unrevoked and unexpired
     (`401 invalid_token`). Its owner must exist and be enabled
     (`401 service_account_owner_disabled`) and hold a role
     (`403 no_role`). Every scope the account stores must still be granted by
     the owner's current role and by the account's own role, as the store
     reads them now (`401 service_account_exceeds_role`). The principal is the
     owner with `via="sa:<name>"`. The scopes stay the account's stored ones.
   - **Access JWT.** One join query checks that the sign-in key `sid` belongs
     to `sub`, is unrevoked and unexpired, and that the principal is enabled,
     and reads their role from agno's store; otherwise
     `401 session_revoked`. A person who holds no role gets `403 no_role`. If
     the JWT's `role` claim differs from the current role,
     `401 session_stale`: the client exchanges its sign-in key again. For a
     person who is not an admin, the role's scopes replace the token's
     (empty) scopes on `request.state.scopes`: ixora's policy checks them, and
     agno's gates downstream read them (the schedule gate, the approval
     bypass, `GET /auth/me`).
5. For a route in ixora's scope map, checks the scopes:
   `403 insufficient_scope` if one is missing. A listing of agents
   (`GET /agents:runtime`, `auth.scopes.LISTINGS`) also admits a caller who
   may read only some agents (`agents:<id>:read`), as agno's listings do, and
   lists only those.
6. For an unmapped route, refuses every non-admin with `403 route_unmapped`.
7. When the response starts, writes the request's row of agno's decision
   trail (`access.denied` for a `401` or `403`, with the refusal's error id;
   otherwise `access.allowed`), except for the allowed request of a person
   or a service account to an agno route, whose row agno's gate wrote. See
   [auth/README.md](../../auth/README.md#agnos-audit-trail).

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
   because agno's `Authorization` takes no extra mappings: against the token's
   scopes for an admin or a service account, and against the role's scopes
   for any other person. It covers connections, agent sources, the model override,
   versions, manifests, toolsets, skills, toolkits, model providers and the
   catalog writes, the vault, users, and agno routes that agno's own map
   leaves out:
   - agent, team and workflow run resume, agent and team session fork, and
     agent and team session compaction (`agents:run`, `teams:run`, `workflows:run`);
   - `GET /authz/*`, agno's role API, admin only (`agent_os:admin`); every
     write there is refused before the policy lookup;
   - `/queue` and `/queue/*` on every method, admin only (`agent_os:admin`):
     the durable queue's operator routes;
   - agno's `GET /filesystem` and `GET /filesystem/*` (`agents:read`). agno's
     own map asks `filesystem:read`, which only `admin` holds, so
     `app.factory.ungate_filesystem_paths` passes agno's `AuthMiddleware`
     `AGNO_SCOPE_OVERRIDES` (`GET /filesystem/*` needs no scope there), and
     agno filters what the routes return ([filesystems.md](../filesystems.md#browsing-files)).
3. **agno.** agno's default map, with the `/company/*` routes
   (`get_default_scope_mappings(company=True)`). agno's `AuthMiddleware` has
   already checked these, on the token's scopes or the caller's role.
4. **Any caller.** Authenticated, no scope: `GET /auth/me`, `GET /auth/scopes`,
   `POST /auth/login-links`, every method on `/mcp` and `/mcp/*`, and the A2A
   routes under `/a2a/*`. Each MCP tool checks the scope of the REST route it
   stands for; agno checks each A2A method's scope inside its route.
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
  schedules, approvals, knowledge, learnings, evals and service accounts to the
  caller's agno `user_id`. So is a component until it is published; then every
  caller its scopes allow sees and runs it, and only its owner changes it.
  Callers holding `agent_os:admin` see everything.
- A service account's own sessions, memories and traces are keyed by
  `sa:<name>`. Its runs use the connections the agent's sources name, and
  its connection reveals are audited to its owner. It cannot name another
  connection for a run: only a person's own run takes an override.
- agno's learnings router pins a non-admin's `POST /learnings` to the caller's
  agno `user_id` (the name, or `sa:<name>`): a body without a `user_id` is
  theirs, another user's `user_id` or session is refused, and only an admin
  creates a shared learning.
- Handler-level owner rules (apply, rollback, archive, model and sources) live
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
  `/auth/logout`, `/auth/login-links`, `/auth/users*`, `/auth/roles*`,
  `/auth/service-accounts*`, and `DELETE` on `/service-accounts*` (agno's
  `POST /service-accounts` is `403 service_account_mint_moved` in both modes).
- The boot inserts the `local` principal row with its fixed id and logs a
  warning. `local` holds no role in agno's store: wherever ixora reads its
  role (toolkit ownership, for one), it reads as `admin`.

## Rate limiting

- `/auth/login`, `/auth/token` and `/auth/logout` are limited per client IP by
  `AUTH_RATE_LIMIT`, `<requests>/<seconds>` (default `100/60`), as a sliding
  window. Over the limit they return `429 rate_limited` with
  `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset` and
  `Retry-After`.
- Failed password sign-ins are counted per user name and client IP. After 10
  `invalid_credentials` failures in 15 minutes, that name gets
  `429 rate_limited` from that IP until fewer than 10 failures remain in the
  window. Other addresses can still sign in as it. Only failures count.
- At most 4 password checks (PBKDF2) run at once. Redeeming an invite or reset
  code hashes the new password, so it takes one too. A password sign-in that finds
  none free waits up to 15 seconds for one, then gets `429 rate_limited` with
  `Retry-After: 1`. When 512 sign-ins already wait, it gets that 429 at once.
  A freed slot goes to the waiting sign-in whose client IP runs the fewest
  checks, oldest first. People who share one address can use every slot
  while nobody else waits, and fewer addresses than slots cannot keep the
  slots from others. That holds while `AUTH_RATE_LIMIT` allows at most 170
  requests per window (the default does): above that, 3 addresses can fill
  the queue of 512 waiting sign-ins.
- Many addresses still can. The password checks per second are fixed, so a
  flood from about 4 / (check time x per-address rate) addresses denies most
  password sign-ins while it lasts: about 22 addresses at 0.11 s a check and
  the default `AUTH_RATE_LIMIT`, about 6 at 0.4 s. A waiting sign-in holds no
  worker thread, so the flood stalls no other route, and sign-in keys and
  tokens keep working.
- The limiter is in memory and per process, and resets on restart. It is abuse
  prevention, not a security guarantee.
- The limiter keys on `request.client.host`. Behind a proxy, set
  `FORWARDED_ALLOW_IPS` (read by uvicorn) so that address is the real client,
  not the proxy ([config.md](../config.md#authentication)).
