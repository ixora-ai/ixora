# Authentication

People sign in and receive short-lived access JWTs. Machines use agno service
accounts. agno's `AuthMiddleware` verifies both kinds of credential and enforces
agno's route scopes. ixora's `CallerMiddleware` runs inside it. It resolves the
ixora principal, enforces the scopes of ixora's own routes, and refuses every
route without an access policy to anyone but an admin.

The `ixora` CLI wraps these routes: `ixora login`, `logout`, `whoami`, `ui`,
`users`, and `service-accounts` (alias `sa`).

For the architecture, operator procedures and security model across auth,
connections and the vault, start at [docs/auth/](../docs/auth/README.md). This
page is the module reference.

## Modes

One setting, `IXORA_AUTH`:

| Value | Behaviour |
|---|---|
| `token` (default) | Every request needs a credential, except the public paths below. |
| `none` | Local development only: the boot refuses it unless `RUNTIME_ENV=dev`. agno's middleware is not installed. Every request runs as the built-in admin `local`. The routes that issue or check credentials answer `409 auth_disabled`. The name `local` is reserved. |

`none` serves only the local machine. Every request, WebSocket upgrades
included, needs a `Host` of `localhost`, `127.0.0.1` or `[::1]` (any port),
which defeats DNS rebinding, and, when it carries an `Origin`, a page on one of
those hosts (`http` or `https`, any port), which stops a page elsewhere from
posting to the API: a form post needs no CORS preflight. Anything else is
`403 loopback_only`. CORS allows the same origins, whatever `CORS_ORIGINS`
says. The peer address is not checked: in a container, requests from the host
arrive from the bridge gateway, not from loopback. What keeps other machines
out is the published port (`127.0.0.1:8000` in the repo's compose); other
containers on the stack's network can still reach the API.

A token-mode boot disables `local`, so schedules created under `none` stop
running as it (`401 schedule_owner_inactive`); a `none` boot enables it again.

## Principals, roles and scopes

A principal is a person: a name (`^[a-z0-9][a-z0-9._-]{0,63}$`) and one role.
A principal owns their sign-in keys, their stored IBM i connections and those
connections' passwords, their personal skills and toolkits and those toolkits'
header values, and the service accounts they mint. A service account's skills
and toolkits belong to its person. Status is derived: `disabled` once
disabled, `invited` until the first credential exists, otherwise `active`.

Roles live in agno's role store (`auth/roles.py`), in the main database
(`ai.agno_authz_*`):

- **One record.** The store holds each person's role and each role's scopes.
  `ixora.principals` has no role column. agno's gate and ixora's caller
  middleware both read the store on each request, so a role edit applies on
  the next request, with no new token.
- **Slugs.** A role named `member` is stored as `role:member`. agno keeps
  subjects and roles in one namespace, and a principal name cannot hold a
  colon, so no person can collide with a role. ixora's API speaks bare names.
- **Allow-only scopes.** A scope is a cell of the scope matrix
  (`resource:action`) or `<agents|teams|workflows>:<id>:<action>`.
- **Admin-only scopes.** `agent_os:admin`, `users:write`, `users:delete`,
  `config:write`, `vault:write` and `vault:delete` cannot be put in a role.
  Only the `admin` role holds them, through `agent_os:admin`. Each is
  admin-equivalent: `users:write` resets a peer's password, `config:write`
  repoints model providers, the vault scopes replace or drop instance secrets.
- **Writes.** ixora's routes are the only write path. agno's `/authz` API is
  read-only here (`403 authz_read_only` for every write) and admin-only to
  read.
- **Shipped templates** (`TEMPLATES`, with a template version each). The boot
  creates `admin` and `member` once and records the version applied in
  `ixora.role_templates`. A later template version adds only the scopes that
  version adds: scopes an admin removed stay removed, and a deleted `member`
  stays deleted.

The shipped roles:

- `admin` holds agno's `agent_os:admin`, which covers every scope. It is
  locked.
- `member` is the default role for invites. It holds:
  - `config:read`;
  - read and run on agents, teams and workflows;
  - `agents:delete`, `components:read`, `components:write` and
    `components:delete`: they apply agents and archive them. The handlers keep
    changes (apply, rollback, model, bindings, archive) to the agent's owner
    or an admin; code-defined and unowned agents are admin-only;
  - their own sessions, memories and schedules (read, write, delete) and
    approvals (read, write);
  - read on traces and metrics;
  - knowledge, learnings and evals: read, write, delete. agno's user
    isolation keeps writes to the caller's own rows; shared (unowned) rows
    stay admin-only to change. agno's learnings router gives a member's
    `POST /learnings` their own `user_id`, so it never creates a shared
    learning;
  - connections: read, write, delete, and `connections:run` (explore);
  - skills and service accounts: read, write, delete. Every member reads
    every skill; the handlers keep writes to a member's own personal skills,
    only admins push or delete instance skills, and an admin may delete
    another person's ([docs/skills.md](../docs/skills.md));
  - toolkits (external MCP servers): read, write, delete. The handlers keep a
    member to their own personal toolkits, the built-in and instance ones; only
    admins add, change or remove instance toolkits or reach private addresses
    from a personal one ([docs/toolkits.md](../docs/toolkits.md)).

  Members do not hold agent, team or workflow writes through agno's routes,
  team or workflow deletes, `metrics:write`, `registry:read`, `config:write`,
  `users:*` or `vault:*`.

A person with no role (only a direct database edit, or a failed write, leaves
one) cannot sign in or call anything: `403 no_role`. A person with two
assignments (only a direct database edit) is refused with
`503 auth_unavailable`: no role is picked.

`config:write` ("administrative writes") guards the model catalog
(`POST /models`, `DELETE /models/{model}`), the default model
(`PUT` and `DELETE /models/default`) and every model provider route,
`GET /model-providers` included, as well as agno's database-migrate routes.
Members see only the catalog and the default model, through `GET /models` and
`GET /models/default` (`config:read`). Granting `config:write` to a service
account lets that account add a provider or change its URL, and so redirect
every model call that provider serves: grant it only to automation you trust
with the instance's model traffic.

`Principal.is_admin` comes from the request's scopes, not from the role: an
admin's service account scoped to `connections:read` has no admin reach. An
admin's access JWT carries `agent_os:admin`; every other access JWT carries no
scopes. For a person who is not an admin, the caller middleware puts the role's
scopes on `request.state.scopes`, where ixora's route policy and agno's gates
downstream (schedules, service-account mint, approvals) read them.

## Credentials

| Credential | Format | Lifetime | Accepted by |
|---|---|---|---|
| Password | PBKDF2-HMAC-SHA256, 600,000 iterations, 12 to 1024 characters | until reset | `POST /auth/login` |
| Sign-in key | `ixp_` + 43 base62 characters + a 6-character CRC32 checksum | bootstrap: never; `cli`: 90 days; `browser`: 7 days; from a login link: no later than its parent key | `POST /auth/token`, `POST /auth/logout` |
| One-time code | `ixc_` + the same body and checksum | invite 72 h, reset 24 h (1 to 720 h per call); login link 60 s | `POST /auth/login` |
| Access JWT | HS256; claims `sub`, `scopes` (`["agent_os:admin"]` for an admin, else empty), `role` (the role's name), `sid`, `aud`, `iat`, `exp` | 15 minutes | every other route |
| Service-account token | agno's `agno_pat_…` | 90 days by default; an admin's 1 to 3650 days, or never; a member's at most 90 days | every other route |

- Only the SHA-256 of a sign-in key or code is stored. A new one is returned
  once.
- A login link (`POST /auth/login-links`) records the key the caller signed in
  with (or, for a key that itself came from a link, that key's parent). The
  key the link is redeemed for is that key's child: it expires no later than
  its parent and stops working once its parent is revoked (logout, reset,
  disable). A link whose parent was revoked before it is redeemed is
  `400 invalid_code`.
- The JWT signing keys are derived from the vault keyring with HKDF-SHA256
  (`info=b"ixora-jwt-hs256-v1"`), one per keyring line. The first line signs;
  every line verifies. There is no separate secret.
- The audience is `ixora:<IXORA_SYSTEM_ID>`, or `ixora:default`.
- In token mode the boot refuses `JWT_VERIFICATION_KEY` and `JWT_JWKS_FILE`:
  agno would trust a key in either variable. `OS_SECURITY_KEY` is ignored. The
  vault refuses all three as instance-secret names.
- There are no cookies. Every credential travels in the `Authorization`
  header, which keeps the wildcard CORS configuration safe (`app/cors.py`).

## Route policy

Every route has one policy (`auth/scopes.py:route_policy`), looked up in order:

1. **Public**: `/auth/login`, `/auth/token`, `/auth/logout`, `/healthz`,
   `/favicon.ico`, and agno's own public paths (`/`, `/health`,
   `/info`, `/docs`, `/redoc`, `/openapi.json`, `/docs/oauth2-redirect`,
   `/mcp/server-card`).
2. **ixora's map** (`IXORA_SCOPE_MAPPINGS`): connections, bindings, the model
   override, versions, manifests, toolsets, skills, toolkits, the vault, users,
   reads of agno's `/authz` role API (`agent_os:admin`), and agno routes that
   agno's map leaves out (resume, fork, the disabled `/queue`).
   `CallerMiddleware` checks these scopes against the token's scopes (an
   admin's, or a service account's stored ones) or, for any other person,
   their role's scopes.
3. **agno's default map and the A2A interface's**: agno's `AuthMiddleware` has
   already checked it, on the token's scopes or the caller's role.
4. **Any caller**: `GET /auth/me`, `GET /auth/scopes`, `POST /auth/login-links`,
   and `/mcp` (agno checks each MCP tool's scope itself).
5. **Unmapped**: admins only; everyone else gets `403 route_unmapped`.

Before any of these, `CallerMiddleware` refuses every method other than GET,
HEAD and OPTIONS on `/authz` and `/authz/*`, for every caller:
`403 authz_read_only`.

Paths are matched relative to the AgentOS mount, so the same policy applies
under an `app.multi_main` prefix such as `/full`.
`tests/http/test_route_scopes.py` fails when a route of the app has no policy.

## Service accounts

People mint service accounts through agno's `/service-accounts` routes. agno
validates the scopes, requires `allow_privileged_scopes` for write, delete and
service-account scopes, grants only scopes the caller holds (per-resource forms
such as `agents:order-status:run` included), and records the caller as owner.
With user isolation on, each person lists and revokes only their own accounts;
admins see all of them.

ixora adds:

- **Mint guard.** Only people mint (`403 people_only`). A member's account
  expires within 90 days: `never_expires` or `expires_in_days` over 90 is
  `403 service_account_lifetime` (admins keep agno's range). A name belongs to
  the first owner who used it, revoked accounts included
  (`409 service_account_name_taken`). The check reads agno's table with ixora's
  own SQL (`auth/service_accounts.py`), which raises on a database error, so it
  fails closed (`503 auth_unavailable`).
- **Acting for the owner.** A service account's agno identity is `sa:<name>`:
  its sessions, memories and traces are its own. On IBM i it acts for its
  owner: the owner's connections, default connection and bindings. The vault
  audit records the owner as principal and `sa:<name>` as `via`.
- **Checks on every request.** The account must be unrevoked and unexpired, its
  owner enabled (`401 service_account_owner_disabled`), the owner must hold a
  role (`403 no_role`), and every scope the account stores must still be
  granted by the owner's role, as the store reads it now
  (`401 service_account_exceeds_role`). agno decides an account's requests on
  its stored scopes, never on a role.
- **Cascades.** Disabling a user, and a password reset (when the reset code is
  redeemed), revokes all of their accounts. A role change revokes nothing: an
  account whose scopes the new role no longer grants is refused at use until
  the role grants them again.
  Revocation takes effect at once on the instance that handled it and within
  agno's 30-second verifier cache elsewhere.

## The first admin

- **A stack installed by the ixora CLI.** The CLI generates the admin's
  bootstrap sign-in key and passes only its SHA-256 as
  `IXORA_ADMIN_TOKEN_SHA256`. At boot the server creates the principal `admin`
  and registers the hash (label `bootstrap`, no expiry). Every boot:
  - registers the hash only if no key has it, so a revoked bootstrap key stays
    revoked;
  - revokes the admin's other bootstrap keys;
  - changes nothing when the hash names a key someone signed in for. (`ixora
    login` on a stack instance stores its key where the bootstrap key was.)

  A boot without `IXORA_ADMIN_TOKEN_SHA256` revokes every bootstrap key, so
  none outlives the variable that registered it (logged, and in the audit
  trail).
- **Any other host, or lockout recovery.** Inside the API container:

  ```bash
  python -m auth invite <name> --role admin
  ```

  It prints a one-time code on stdout. `--role` is required and takes any
  existing role (`error: no role 'x'. Roles: admin, member, …` otherwise);
  `--expires-in-hours` (1 to 720) defaults to 72. For an existing user it sets
  the role, re-enables them, and issues a new invite code (never signed in) or
  reset code. Redeem the code with `ixora login --invite <code>` or
  `ixora instances add … --invite <code>`.

  A new `admin` principal created for the bootstrap key gets the `admin` role.
  The boot never grants admin otherwise.

In token mode, a boot where no admin can sign in logs a warning naming that
command.

## Routes

| Route | Who | Result |
|---|---|---|
| `POST /auth/login` `{name, password}` or `{code, password?}`, plus `client` (`cli` or `browser`) and `label` | public | `200 {access_token, token_type, expires_in, sign_in_key, sign_in_key_id, sign_in_key_expires_at, user}`. An invite or reset code without a password answers `400 password_required` and stays usable. A reset revokes every sign-in key and service account. |
| `POST /auth/token` with `Bearer ixp_…` | public | `200 {access_token, token_type, expires_in, user}` with the user's current role. A user with no role gets `403 no_role`. |
| `POST /auth/logout` with `Bearer ixp_…` | public | `204`; revokes that key. Idempotent. |
| `GET /auth/me` | any caller | `{user_id, name, kind, role, scopes, service_account, sign_in_key, default_connection}`. `kind` is `user`, `service_account` or `scheduler`. |
| `GET /auth/scopes` | any caller | The scope matrix: per resource, each action with `{scope, privileged, held}`. |
| `POST /auth/login-links` | people | `201 {code, expires_at}`, a 60-second browser sign-in code. |
| `GET /auth/users` | `users:read` | `[{name, role, status, created_at, activated_at, last_sign_in_at, service_accounts, invited_by}]` |
| `POST /auth/users` `{name, role?, expires_in_hours?}` | `users:write` | `201 {name, role, status, code, expires_at}`. `role` is any existing role (`404 role_not_found`); without it, the default role (`400 role_required` when none is set). |
| `PATCH /auth/users/{name}` `{role}` | `users:write` | `200 {user, resynced_service_accounts}`. Any existing role. A role change revokes no service account. |
| `POST /auth/users/{name}:disable` | `users:write` | `200 {user, revoked_sign_in_keys, revoked_service_accounts, bindings, connections, schedule_owners}`. Idempotent. |
| `POST /auth/users/{name}:enable` | `users:write` | `200 {user}`; no credential comes back. |
| `POST /auth/users/{name}:reset` `{expires_in_hours?}` | `users:write` | `201 {name, purpose, code, expires_at}`: an invite code before activation (72 h), a reset code after (24 h). |
| `DELETE /auth/users/{name}` `?dry_run=true` | `users:delete` | `200 {name, role, status, dry_run, connections, service_accounts, toolkits, agents, bindings, reassigned_toolkits, disabled_schedules, rows}`. Removes the user and all their data for good ([Removing a user](#removing-a-user)). A dry run reports the same and changes nothing. |

The public routes are rate limited per client IP (`AUTH_RATE_LIMIT`, default
`100/60`, in memory; keys whose window passed are dropped). A name that fails
10 password sign-ins in 15 minutes from one client IP is refused from that IP
for the rest of the window; other addresses can still sign in as it, so
nobody can lock `admin` out. At most 4 password checks (PBKDF2) run at once;
one that waits more than 2 seconds for a slot gets `429 rate_limited`.
Behind a proxy, set `FORWARDED_ALLOW_IPS` so the server sees client addresses.

## Refusals

ixora's refusals are `{"detail": "<message>", "error_id": "<id>", …}`. agno's
own refusals carry `detail` only, for example
`Insufficient permissions. Required scope(s): registry:read`.

| Status | `error_id` | Meaning |
|---|---|---|
| 401 | `authentication_required` | No credential reached the caller middleware. |
| 401 | `invalid_credentials` | Wrong name or password, or an unusable sign-in key. |
| 401 | `session_revoked` | The JWT's sign-in key was revoked or expired, or the user is disabled. |
| 401 | `session_stale` | The user's role changed after the JWT was issued; exchange the key again. |
| 401 | `invalid_token` | The service account was revoked or expired. |
| 401 | `service_account_owner_disabled` | The account's owner is disabled or gone. |
| 401 | `service_account_exceeds_role` | The account stores a scope its owner's role no longer grants. |
| 401 | `schedule_owner_inactive` | A schedule fired for an owner who is no longer active. |
| 400 | `invalid_code` | The code is unknown, used, expired, or its user is disabled. |
| 400 | `password_required` | The code needs a password; carries `name`, `role`, `purpose`. |
| 400 | `weak_password` | The password is not 12 to 1024 characters. |
| 400 | `role_required` | An invite named no role and no default role is set. |
| 403 | `insufficient_scope` | The caller lacks a scope of ixora's map. |
| 403 | `route_unmapped` | The route has no policy and the caller is not an admin. |
| 403 | `people_only` | A service account or schedule tried to mint an account or a login link. |
| 403 | `service_account_lifetime` | A member asked for an account that never expires or lives more than 90 days. |
| 403 | `loopback_only` | `IXORA_AUTH=none`: the request's `Host` or `Origin` is not on this machine. |
| 403 | `no_role` | The person (or a service account's owner) holds no role. An admin sets one: `ixora users role <name> <role>`. |
| 403 | `authz_read_only` | A write to agno's `/authz` API: change roles through ixora's routes. |
| 404 | `user_not_found` | No such user. |
| 404 | `role_not_found` | No such role. |
| 409 | `user_exists` | The name is taken; reset or enable the user instead. |
| 409 | `user_disabled` | Enable the user before issuing a code. |
| 409 | `last_admin` | The last active admin cannot be demoted, disabled or removed. |
| 409 | `cannot_remove_self` | An admin cannot remove themselves. |
| 409 | `bootstrap_admin` | `admin` cannot be removed while `IXORA_ADMIN_TOKEN_SHA256` is set: the next boot would re-create it. |
| 409 | `service_account_name_taken` | Another user's account holds or held the name. |
| 409 | `auth_disabled` | `IXORA_AUTH=none` has no credentials to issue or check. |
| 422 | `invalid_request` | The body failed validation. |
| 429 | `rate_limited` | Too many requests, failed sign-ins, or sign-ins at once. |
| 503 | `auth_unavailable` | The database could not answer; the request is refused, not let through. |

## Removing a user

`DELETE /auth/users/{name}` (`auth/removal.py`) deletes the user and
everything stored for them in one transaction:

- in the `ixora` schema: sign-in keys, one-time codes, connections (the
  default among them), personal toolkits, every vault secret they own (each
  delete gets a `vault_audit` row; the audit trail stays), bindings on their
  connections (those slots become unbound) and on their stored agents, and
  those agents' model overrides. Every other reference to them (who invited,
  bound, or set something) becomes NULL;
- the stored agents, teams and workflows they or their service accounts own,
  with their versions and links. Other users' schedules aimed at them are
  disabled, as agno's own delete does;
- every row keyed by their agno `user_id` (their name, or `sa:<name>` for each
  service account they ever owned) in every base table with a text `user_id`
  column outside `ixora`: service accounts, sessions and runs, memories,
  learnings, traces and their spans, schedules and their runs, approvals,
  evals, metrics, tool results, personal skills, knowledge contents and
  vector rows;
- the principal. The name is free for a new invite.

Kept: instance toolkits they added (recorded as the caller's; their header
values are sealed again under the caller), instance skills they pushed, and
versions they applied of other people's agents.

After the commit the route evicts the removed service accounts' tokens from
agno's verifier cache, closes the Mapepire pools of the removed connections,
and clears the stored-skills cache. Refused: yourself, the last active admin,
and `admin` while `IXORA_ADMIN_TOKEN_SHA256` is set. A run already in flight
for the user can still write its session after the removal.

## What agno and ixora see

agno's `AuthMiddleware` sets `request.state.authenticated`, `user_id` (the
JWT's `sub`, `sa:<name>`, or `__scheduler__`), `scopes`, `admin_scope`
(`agent_os:admin`) and `user_isolation_enabled` (on). Isolation scopes
sessions, memories, traces, schedules, components and service accounts to the
caller; admins see everything.

`CallerMiddleware` then sets `request.state.principal` and the
`auth.context.current_principal` context variable, for code without a
`Request`, and, for a person who is not an admin, replaces
`request.state.scopes` with their role's scopes. The principal is always the person: for a service account it is the
owner with `via="sa:<name>"`.

## Scheduled runs

agno's scheduler fires a schedule by calling the server's own run endpoint
with the internal service token. The caller middleware attributes the run to
the schedule's owner (`X-Schedule-Owner`): a person, who must be active, or a
service account, whose account and owner must be active. The principal is then
that person with `via="__scheduler__"` and no admin reach; an unowned schedule
runs as `__scheduler__`. Under `IXORA_AUTH=none` the loopback also runs as
`__scheduler__`: a scheduled run uses bindings only, never a default
connection.

## Audit trail

`ixora.auth_audit` (`auth/audit.py`) records each auth event in the
transaction of the change: `at`, `actor` (the principal, `container-exec` for
`python -m auth`, `boot`, or NULL for an unauthenticated caller), `via`
(`sa:<name>` or `__scheduler__`), `action`, `target`, `source_ip`,
`credential_id` (a sign-in key or service account) and `detail`. Actions:
`sign_in`, `sign_in.failed`, `token.refused` (a known sign-in key that is
revoked, expired or whose user is disabled), `invite.issue`, `reset.issue`,
`login.issue`, `invite.redeem`, `reset.redeem`, `login.redeem`, `role.change`,
`user.disable`, `user.enable`, `user.remove`, `service_account.mint`,
`service_account.revoke` (through agno's routes, recorded once agno answers
2xx), `bootstrap.register` and `bootstrap.revoke`. The accounts a disable,
reset or removal revokes are in that row's `detail`. The rows outlive the
users they name. `python -m vault rotate` records `container-exec` in the
vault audit.

Role and assignment changes are also on agno's change trail
(`ai.agno_authz_audit`), written by agno's role store with the actor: the
caller's agno `user_id`, `boot`, `container-exec`, or `migration` (the move of
`principals.role` into the store).

## WebSockets

In token mode the caller middleware refuses every WebSocket upgrade (close
code 1008): agno checks a WebSocket's credential once, at the start, and never
again (disable, demotion, expiry). No ixora client uses WebSockets. Under
`IXORA_AUTH=none` they pass, from this machine only.

A WebSocket run has no request principal, and agno lets an admin name any
`user_id` there. Its IBM i tool calls therefore run on bindings only, never on
a default connection. The same holds for any run whose `user_id` does not name
the request's principal.

## Module layout

| File | Purpose |
|---|---|
| `principals.py` | `Principal`, credential formats, `PrincipalService` (sign-in, codes, users, bootstrap) |
| `audit.py` | The auth audit trail |
| `removal.py` | Removing a user and all their data |
| `passwords.py` | PBKDF2 password hashing |
| `issuer.py` | Access JWTs and their signing keys |
| `roles.py` | agno's role store (`role_store`), slugs, the shipped templates and their boot reconcile, scope validation, the roles lock |
| `scopes.py` | Route policy, `holds`, `missing_scopes`, the scope catalog |
| `service_accounts.py` | ixora's SQL against agno's service-account and schedule tables |
| `caller.py` | `CallerMiddleware` |
| `router.py` | The `/auth` routes |
| `dependencies.py` | The `current_principal` FastAPI dependency (401), and `person_access_token` for `app.multi_main`'s `/instances` |
| `context.py` | The `current_principal` and `client_ip` context variables |
| `bootstrap.py` | Boot step: refuse planted JWT keys and `none` outside dev, the shipped roles, the `local` principal, the bootstrap key |
| `__main__.py` | `python -m auth invite` |
| `rate_limit.py` | In-memory sliding-window rate limiter |
