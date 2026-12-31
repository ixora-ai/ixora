# Authentication

People sign in and receive short-lived access JWTs. Machines use agno service
accounts. agno's `AuthMiddleware` verifies both kinds of credential and enforces
agno's route scopes. ixora's `CallerMiddleware` runs inside it. It resolves the
ixora principal, enforces the scopes of ixora's own routes, and refuses every
route without an access policy to anyone but an admin.

The `ixora` CLI wraps these routes: `ixora login`, `logout`, `whoami`, `ui`,
`users`, `roles`, `service-accounts` (alias `sa`), `mcp add` (which mints a
service account) and `audit` (agno's audit trails).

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
- **Writes.** ixora's routes are the only write path: `/auth/roles` for roles,
  `PATCH /auth/users/{name}` for a person's role, `/auth/service-accounts` for
  an account's. Only an admin, signed in as a person, changes a role; a
  service account gets `403 people_only`, admin-role ones included. agno's
  `/authz` API is read-only here (`403 authz_read_only` for every write) and
  admin-only to read.
- **Locked and default.** `admin` and `scheduler` are locked: they cannot be
  edited or deleted (`409 role_locked`), and `admin` always holds
  `agent_os:admin`. The default role (the one an invite without a role gets)
  cannot be deleted (`409 role_default`), nor can a role a person or an
  unrevoked service account holds (`409 role_in_use`, with the holders). `POST
  /auth/roles/{name}:reset` restores a built-in role to its shipped
  template, re-creating a deleted `member`.
- **Shipped templates** (`TEMPLATES`, with a template version each). The boot
  creates `admin`, `member` and `scheduler` once and records the version applied in
  `ixora.role_templates`. A later template version adds only the scopes that
  version adds: scopes an admin removed stay removed, and a deleted `member`
  stays deleted.

The shipped roles:

- `admin` holds agno's `agent_os:admin`, which covers every scope. It is
  locked.
- `scheduler` is the role of the scheduler's own service account,
  `scheduler-worker` (see Scheduled runs), and of nobody else: giving it to a
  person (an invite, `PATCH /auth/users/{name}`, `python -m auth invite`) or
  to a minted account is `409 role_reserved`. It holds agno's `SCHEDULER`
  scopes (read and run on agents, teams, workflows and Mini Agent,
  `schedules:read`, `schedules:run`, `goals:read`, `projects:read` and
  `:write`, `tasks:read` and `:write`, `wiki:read`, `findings:read` and `:write`) plus read and run on Ixora
  Assistant (`teams:superagent`). It does not name Platform Builder, because
  agno refuses a schedule on it. It is locked.
- `member` is the default role for invites. It holds:
  - `config:read`;
  - read and run on agents, teams and workflows;
  - `agents:delete`, `components:read`, `components:write` and
    `components:delete`: they apply agents and archive them. The handlers keep
    changes (apply, rollback, model, approval mode, archive) to the
    agent's owner or an admin; code-defined and unowned agents are
    admin-only. An owner's `bypass` approval mode removes the confirmation
    pause from the owner's own runs only; an admin's applies to everyone who
    runs the agent. A team leader's tools follow only the instance default,
    which admins alone set;
  - their own sessions, memories and schedules (read, write, delete) and
    approvals (read, write);
  - read on traces and metrics;
  - knowledge, learnings and evals: read, write, delete. agno's user
    isolation keeps writes to the caller's own rows; shared (unowned) rows
    stay admin-only to change. The same scopes create, change and remove
    knowledge bases (`/knowledge-bases`), which every member shares
    ([docs/knowledge.md](../docs/knowledge.md#created-knowledge-bases)). agno's learnings router gives a member's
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
    from a personal one ([docs/toolkits.md](../docs/toolkits.md));
  - Company OS: `company`, `goals`, `sources`, `routines`, `projects`,
    `tasks`, `wiki` and `decisions`, each `:read` (template version 2);
    `goals`, `sources`, `routines`, `projects` and `tasks`, each `:write`
    and `:delete`, and `wiki:write` (template version 3). The owner checks
    keep a member's writes to their own records
    ([below](#company-os-and-ixora-assistant));
  - agno's built-in components, each by name (template version 4):
    `teams:superagent:read` and `:run` (Ixora Assistant),
    `agents:platform-builder:read` and `:run`, `agents:miniagent:read` and
    `:run` (the default executor of Routines and Tasks). Since agno 3.3
    `agents:run` and `teams:run` do not reach a built-in component. A role
    an admin wrote is not changed: the boot log names each role without
    these scopes and the `ixora roles edit <role> --add <scope>` command
    that adds them. Until then its members cannot chat with Ixora
    Assistant, and their Routines and Tasks on Mini Agent are refused;
  - `registry:read` and `metrics:write` (template version 5).
    `registry:read` lets os.agno.com Studio's builder and Platform Builder
    list the registry's tools, models and knowledge bases (`GET /registry`).
    The registry shows class paths, model ids and provider names, never a
    URL or a key. `metrics:write` refreshes the metrics members read;
  - `findings:read` (template version 6). Members read the Findings that
    Routines and agents reported. A Finding has no owner and acknowledging
    one clears it for everyone, so `findings:write` stays with admins.

  Members do not hold `agents:write`, `teams:write`, `teams:delete`,
  `workflows:write`, `workflows:delete`, `approvals:delete`, `config:write`,
  `company:write`, `decisions:write`, `findings:write`, `users:*` or
  `vault:*`. A member builds
  agents, teams and workflows in Studio through `/components`
  (`components:write`), so the agents, teams and workflows write and delete
  scopes guard no route a member needs: agno 3.3 lists create, edit and
  delete routes for them in its scope map but serves none. The one route
  `teams:write` guards is `PATCH /teams/{id}/model`, which switches a
  code-defined team's model for every caller, as the instance default model
  does.

A person with no role (only a direct database edit, or a failed write, leaves
one) cannot sign in or call anything: `403 no_role`. A person with two
assignments (only a direct database edit) is refused with
`503 auth_unavailable`: no role is picked.

`config:write` ("administrative writes") guards the model catalog
(`POST /models`, `DELETE /models/{model}`), the default model
(`PUT` and `DELETE /models/default`), the instance default approval mode
(`PUT` and `DELETE /approval-mode`) and every model provider route,
`GET /model-providers` included, as well as agno's database-migrate routes.
Members see only the catalog, the default model and the default approval
mode, through `GET /models`, `GET /models/default` and `GET /approval-mode`
(`config:read`). Granting `config:write` to a service
account lets that account add a provider or change its URL, and so redirect
every model call that provider serves: grant it only to automation you trust
with the instance's model traffic.

`Principal.is_admin` comes from the request's scopes, not from the role: an
admin's service account scoped to `connections:read` has no admin reach. An
admin's access JWT carries `agent_os:admin`; every other access JWT carries no
scopes. For a person who is not an admin, the caller middleware puts the role's
scopes on `request.state.scopes`, where ixora's route policy and agno's gates
downstream (schedules, approvals) read them.

## Credentials

| Credential | Format | Lifetime | Accepted by |
|---|---|---|---|
| Password | PBKDF2-HMAC-SHA256, 600,000 iterations, 12 to 1024 characters | until reset | `POST /auth/login` |
| Sign-in key | `ixp_` + 43 base62 characters + a 6-character CRC32 checksum | bootstrap: never; `cli`: 90 days; `browser`: 7 days; from a login link: no later than its parent key; `control_plane`: until an email change, disable, reset, a new os.agno.com key or a disconnect revokes it | `POST /auth/token`, `POST /auth/logout` (a `control_plane` key is never shown: only its access JWTs are) |
| os.agno.com token | RS256, signed with the key the instance is connected with; needs `exp`, `sub` (an email), `aud` (the AgentOS id) and `iss` `agent-os-api` | 24 h, set by os.agno.com | every route that takes an access JWT, while the instance is [connected](#control-plane-sign-in-osagnocom) |
| One-time code | `ixc_` + the same body and checksum | invite 72 h, reset 24 h (1 to 720 h per call); login link 60 s | `POST /auth/login` |
| Access JWT | HS256; claims `sub`, `scopes` (`["agent_os:admin"]` for an admin, else empty), `role` (the role's name), `sid`, `jti` (`<sid>.<12 hex>`), `aud`, `iat`, `exp` | 15 minutes | every other route |
| Service-account token | agno's `agno_pat_…`, minted at `POST /auth/service-accounts` holding a role | 90 days by default; an admin's 1 to 3650 days, or never; a member's at most 90 days | every other route |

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

## Control-plane sign-in (os.agno.com)

A person signed in to os.agno.com can use the instance as their own Ixora
user, with the same `user_id`, sessions, runs and approvals as from the CLI.
The link is the email: os.agno.com puts the person's sign-in email in the
token's `sub`, and the Ixora user whose `email` matches signs in.

An admin connects the instance once, in token mode
(`ixora control-plane connect`, `PUT /auth/control-plane`), with the AgentOS
id and the RSA public key that os.agno.com shows for the OS. The connection
is stored in `ixora.control_plane`, and `ControlPlaneExchange`
(`control_plane.py`) reads it on every os.agno.com request, so connecting,
changing the key and disconnecting take effect without a restart.

The exchange sits just outside agno's `AuthMiddleware`. It handles a bearer
whose JWT header says `RS256`, and verifies it against the stored key: RS256
only, `aud` equal to the AgentOS id, `iss` equal to `agent-os-api`, and `exp`,
`sub`, `aud` and `iss` required. A token that fails, a `sub` that is not an
email, or an instance that is not connected gets `401 invalid_token`. A
verified token is then matched by email:

- **A user has the email.** The middleware replaces the bearer with an ixora
  access JWT for that user, on their `control_plane` sign-in key. The key is
  made on first use, and made again after something revoked it. Everything
  inside sees an ordinary ixora user, so the user's Ixora role decides what
  they can do; os.agno.com's org roles and scopes count for nothing.
- **No user has the email.** In the default `invite` join mode the answer is
  `403 not_invited`, so membership of the os.agno.com org gives no access on
  its own. In `auto` join mode the instance makes a user holding the default
  role, named from the part of the email before the `@`
  (`name_from_email`: lowercase, other characters as `-`, never `local`, and
  `-2`, `-3` and so on when the name is taken).
- **The user is an admin.** An admin signs in through os.agno.com only after
  `ixora users edit <name> --allow-control-plane`; until then the answer is
  `403 control_plane_admin`. The email is the whole link, so the instance
  trusts os.agno.com to keep each account's email its owner's. That trust is
  acceptable for a member but is a choice for an admin
  ([security model](../docs/auth/security-model.md)).
- **The user is disabled**: `401 account_disabled`. **The user holds no
  role**: `403 no_role`.

These events revoke `control_plane` sign-in keys, which stops the access JWTs
made from them at their next request:

- a change or removal of a user's email, a withdrawn admin allowance, and a promotion to admin without the allowance (that user's key; a login-link key made from it stops with it);
- a connect with another key or AgentOS id, and a disconnect (every user's key).

Service accounts, CLI keys and emails are left alone. Every bearer that is not
RS256 (ixora's HS256 JWTs, service-account tokens) passes the middleware
untouched. With `IXORA_AUTH=none` the middleware is not installed and the
connect route answers `409 auth_disabled`.

The exchange handles HTTP only. A WebSocket upgrade is refused in token mode
whatever its credential ([WebSockets](#websockets)), so an os.agno.com user
gets no WebSocket either.

## Route policy

Every route has one policy (`auth/scopes.py:route_policy`), looked up in order:

1. **Public**: `/auth/login`, `/auth/token`, `/auth/logout`, `/healthz`,
   `/favicon.ico`, and agno's own public paths (`/`, `/health`,
   `/info`, `/docs`, `/redoc`, `/openapi.json`, `/docs/oauth2-redirect`,
   `/mcp/server-card`).
2. **ixora's map** (`IXORA_SCOPE_MAPPINGS`): connections, the model
   override, versions, manifests, toolsets, skills, toolkits, shared file
   stores, agno's `/filesystem` browser (`agents:read`; agno filters what it
   returns by agent, user and Company access, and its own gate asks no scope
   there: `AGNO_SCOPE_OVERRIDES`), the vault, users,
   role writes (`agent_os:admin`), `/auth/service-accounts`
   (`service_accounts:read` and `:write`), reads of agno's `/authz` role API
   (`agent_os:admin`), and agno routes that agno's map leaves out (resume,
   fork, session compaction, and the durable queue's `/queue` routes,
   admin-only).
   `CallerMiddleware` checks these scopes against the token's scopes (an
   admin's, or a service account's stored ones) or, for any other person,
   their role's scopes. `GET /agents:runtime` also admits a caller who may
   read only some agents (`agents:<id>:read`) and lists only those, as agno's
   `GET /agents` does.
3. **agno's default map**: agno's `AuthMiddleware` has already checked it, on
   the token's scopes or the caller's role.
4. **Any caller**: `GET /auth/me`, `GET /auth/scopes`, `GET /auth/roles`,
   `GET /auth/roles/{name}`, `POST /auth/login-links`, `/mcp` (agno checks
   each MCP tool's scope itself), and `/a2a/*` (agno checks each A2A method's
   scope inside the route).
5. **Unmapped**: admins only; everyone else gets `403 route_unmapped`.

Before any of these, `CallerMiddleware` refuses, for every caller, every
method other than GET, HEAD and OPTIONS on `/authz` and `/authz/*`
(`403 authz_read_only`), agno's own mint, `POST /service-accounts`
(`403 service_account_mint_moved`), and every other agno write to an account
except its revoke (`403 service_account_write_refused`).

Paths are matched relative to the AgentOS mount, so the same policy applies
when the app is mounted under a path prefix such as `/full`.
`tests/http/test_route_scopes.py` fails when a route of the app has no policy.

## Service accounts

A service account holds one role. Its stored scopes, the scopes agno decides
its requests on, are the meet of its role's scopes and its owner's role's
scopes (`auth/service_accounts.py`, `resync`): each scope both grant, in its
narrower form. agno never applies a managed role to a service-account token,
so ixora keeps the stored scopes in sync.

- **Mint** (`POST /auth/service-accounts`, `auth/sa_router.py`). Only people
  mint (`403 people_only`). The role must exist and the caller's role must
  hold every scope of it: a role it does not is one `GET /auth/roles` hides
  from the caller, so it answers the same `404 role_not_found`. A role with
  privileged scopes (write, delete, `service_accounts:*`, `agent_os:admin`)
  needs `allow_privileged` (`400 privileged_scopes`, with `scopes`). A member's account expires within
  90 days: `never_expires` or `expires_in_days` over 90 is
  `403 service_account_lifetime` (admins: 1 to 3650 days, or never). A name
  belongs to the first owner who used it, revoked accounts included
  (`409 service_account_name_taken`); an active account of the same name is
  `409 service_account_exists`. agno's own mint, `POST /service-accounts`, is
  refused (`403 service_account_mint_moved`): it would store raw scopes and
  no role. agno 3.3.6 can also suspend an account (`PATCH
  /service-accounts/{id}`) and issue, rotate and revoke named tokens under it
  (`/service-accounts/{id}/tokens…`): those writes are refused
  (`403 service_account_write_refused`), because an account here has one token.
  agno's read and revoke routes stay.
- **The scheduler's account.** `scheduler-worker` is the system's: agno
  creates it at startup (see Scheduled runs), with no owner. The listing
  shows it with `system: true` and role `scheduler`. Minting its name,
  setting its role and revoking it (agno's `DELETE /service-accounts/{id}`)
  are `403 system_service_account` for every caller, so `ixora sa rotate`
  cannot replace it either.
- **Role set** (`PATCH /auth/service-accounts/{name}`). The owner, or an
  admin, gives an active account another role, under the same checks against
  the owner's role. An admin, who sees every role, gets `403
  role_exceeds_owner` (with `missing`) for a role beyond the owner's. It is
  also how an account minted before roles gets one.
- **Resync.** The stored scopes follow both roles: on every role scopes edit
  and reset (the accounts holding the role, or whose owner holds it), every
  owner role change (`PATCH /auth/users/{name}`, `python -m auth invite`), and
  at boot. A resync clamps and widens; it never revokes, and an account whose
  meet is empty keeps working with no scopes. It also runs when nothing
  changed, so retrying a request heals a sync that did not commit. The routes
  name the re-scoped accounts (`resynced_service_accounts`) and evict them
  from agno's 30-second verifier cache; `python -m auth invite` runs in
  another process, so there the cache converges within 30 seconds. Widening
  reaches the accounts too: the admin who adds a scope to a role consents
  for the accounts that hold it.
- **Acting for the owner.** A service account's agno identity is `sa:<name>`:
  its sessions, memories and traces are its own. On IBM i it acts for its
  owner: the owner's connections. The vault
  audit records the owner as principal and `sa:<name>` as `via`.
- **Checks on every request.** The account must be unrevoked and unexpired, its
  owner enabled (`401 service_account_owner_disabled`), the owner must hold a
  role (`403 no_role`), and every scope the account stores must still be
  granted by the owner's role and by the account's own role, as the store
  reads them now (`401 service_account_exceeds_role`). agno decides an
  account's requests on its stored scopes, never on a role.
- **Accounts minted before roles** have no role. They keep their stored
  scopes and never resync; only the owner's role bounds them. After the
  owner's role narrows, such an account is refused until the role widens
  again or `PATCH /auth/service-accounts/{name}` gives it a role.
- **Cascades.** Disabling a user, and a password reset (when the reset code is
  redeemed), revokes all of their accounts; removing a user deletes them. A
  role change revokes nothing.
  Revocation takes effect at once on the instance that handled it and within
  agno's 30-second verifier cache elsewhere.

## The first admin

- **A bootstrap key you set (`IXORA_ADMIN_TOKEN_SHA256`).** The operator
  generates the admin's bootstrap sign-in key and passes only its SHA-256 as
  `IXORA_ADMIN_TOKEN_SHA256` (an example is `docs/railway.md`, Deploy step 5).
  At boot the server creates the principal `admin` and registers the hash
  (label `bootstrap`, no expiry). Every boot:
  - registers the hash only if no key has it, so a revoked bootstrap key stays
    revoked;
  - revokes the admin's other bootstrap keys;
  - changes nothing when the hash names a key someone signed in for.

  A boot without `IXORA_ADMIN_TOKEN_SHA256` revokes every bootstrap key, so
  none outlives the variable that registered it (logged, and in the audit
  trail).
- **Any instance (the usual way), and lockout recovery.** Inside the API container:

  ```bash
  python -m auth invite <name> --role admin
  ```

  It prints a one-time code on stdout. `--role` is required and takes any
  existing role (`error: no role 'x'. Roles: admin, member, …` otherwise);
  `--expires-in-hours` (1 to 720) defaults to 72. For an existing user it sets
  the role, re-enables them (a disabled user's password is cleared), and
  issues a new invite code (never signed in) or reset code. Redeem the code
  with `ixora login --invite <code>` or
  `ixora instances add … --invite <code>`.

  A new `admin` principal created for the bootstrap key gets the `admin` role.
  The boot never grants admin otherwise.

In token mode, a boot where no admin can sign in logs a warning naming that
command.

## Routes

| Route | Who | Result |
|---|---|---|
| `POST /auth/login` `{name, password}` or `{code, password?}`, plus `client` (`cli` or `browser`) and `label` | public | `200 {access_token, token_type, expires_in, sign_in_key, sign_in_key_id, sign_in_key_expires_at, user}`. An invite or reset code without a password answers `400 password_required` and stays usable. A reset revokes every sign-in key and service account. A `name` that is not a valid user name answers `422 invalid_request` before any password check. |
| `POST /auth/token` with `Bearer ixp_…` | public | `200 {access_token, token_type, expires_in, user}` with the user's current role. A user with no role gets `403 no_role`. |
| `POST /auth/logout` with `Bearer ixp_…` | public | `204`; revokes that key. Idempotent. |
| `GET /auth/me` | any caller | `{user_id, name, kind, role, scopes, service_account, sign_in_key, default_connection, email}`; `email` is a person's os.agno.com email, else `null`. `kind` is `user`, `service_account` or `scheduler`. `role` is the person's (an account's owner's); `service_account.role` is the account's own, `null` for one minted before roles. |
| `GET /auth/scopes` | any caller | The scope matrix: per resource, each action with `{scope, privileged, reserved, held}`. `reserved`: only the admin role holds it. |
| `POST /auth/login-links` | people | `201 {code, expires_at}`, a 60-second browser sign-in code. |
| `GET /auth/users` | `users:read` | `[{name, role, status, created_at, activated_at, last_sign_in_at, service_accounts, invited_by, email, control_plane_allowed, control_plane_seen_at}]`. `control_plane_seen_at` is the last os.agno.com sign-in, to five minutes; `null` means not seen yet. |
| `POST /auth/users` `{name?, email?, role?, expires_in_hours?}` | `users:write`, people | `201 {name, role, status, code, expires_at}`. Give a name, an email, or both; without a name the server makes one from the email (`name_from_email`). `role` is any existing role (`404 role_not_found`); without it, the default role (`400 role_required` when none is set). `409 email_taken` when another user has the email. |
| `PATCH /auth/users/{name}` `{role?, email?, allow_control_plane?}` | `users:write`, people | `200 {user, resynced_service_accounts}`. At least one field. A role is any existing role; it resyncs the user's service accounts (also when the role is unchanged) and revokes none. `email: null` clears the email. A changed or cleared email, and `allow_control_plane: false`, revoke the user's os.agno.com sign-in. `409 email_taken`, `422 invalid_email`. |
| `GET /auth/control-plane` | `agent_os:admin` | `200 {connected, os_id, fingerprint, join_mode, connected_by, connected_at}`; all but `connected` are `null` when not connected. `fingerprint` is `SHA256:` and the base64 SHA-256 of the key's DER. |
| `PUT /auth/control-plane` `{os_id, public_key, join_mode?}` | `agent_os:admin`, people | `200`, the status. `join_mode` is `invite` (default) or `auto`. `public_key` is a PEM RSA public key; the one-line form os.agno.com shows is accepted (`422 invalid_public_key`). A different key or AgentOS id revokes every `control_plane` sign-in key. `409 auth_disabled` with `IXORA_AUTH=none`. |
| `DELETE /auth/control-plane` | `agent_os:admin`, people | `200 {revoked_sign_in_keys}`; revokes every `control_plane` sign-in key and keeps the emails. `404 not_connected`. |
| `POST /auth/users/{name}:disable` | `users:write`, people | `200 {user, revoked_sign_in_keys, revoked_service_accounts, connections, schedule_owners}`. Idempotent. |
| `POST /auth/users/{name}:enable` | `users:write`, people | `200 {user}`; a disabled user's password is cleared and no credential comes back; an enabled user is unchanged. |
| `POST /auth/users/{name}:reset` `{expires_in_hours?}` | `users:write`, people | `201 {name, purpose, code, expires_at}`: an invite code before activation (72 h), a reset code after (24 h). |
| `DELETE /auth/users/{name}` `?dry_run=true` | `users:delete`, people | `200 {name, role, status, dry_run, connections, service_accounts, toolkits, agents, reassigned_toolkits, disabled_schedules, rows}`. Removes the user and all their data for good ([Removing a user](#removing-a-user)). A dry run reports the same and changes nothing. |
| `GET /auth/roles` | any caller | `200 [Role]`: `admin`, `member`, `scheduler`, then the others by name. An admin sees every role; anyone else the roles they may give their service accounts and their own. `grantable` is never true for `scheduler`. Role: `{name, description, builtin, locked, default, privileged, scopes, users, service_accounts, grantable}`; `users` and `service_accounts` (holder counts) are `null` for a non-admin. |
| `GET /auth/roles/{name}` | any caller | `200 Role`; `404 role_not_found` also for a role the caller may not see. |
| `POST /auth/roles` `{name, scopes, description?}` | `agent_os:admin`, people | `201 Role`. |
| `PATCH /auth/roles/{name}` `{scopes?, description?, default?: true}` | `agent_os:admin`, people | `200 {role, resynced_service_accounts}`. At least one field. `description: ""` clears it. `default: true` makes it the invite default. A scopes edit resyncs the accounts it reaches, also when the scopes are unchanged. |
| `DELETE /auth/roles/{name}` | `agent_os:admin`, people | `204`. |
| `POST /auth/roles/{name}:reset` | `agent_os:admin`, people | `200 {role, resynced_service_accounts}`: a built-in role (`admin`, `member` or `scheduler`) back to its shipped template. |
| `GET /auth/service-accounts?include_revoked=false` | `service_accounts:read` | `200 [View]`, by owner then name: an admin's every account, anyone else's their own, a service account's none. View: agno's account fields (`id, name, principal, user_id, token_prefix, scopes, created_at, expires_at, last_used_at, revoked_at, created_by`) plus `role` (`null`: minted before roles), `clamped` (the owner's role narrows the account below its role) and `system` (the scheduler's own account). |
| `POST /auth/service-accounts` `{name, role, allow_privileged?, expires_in_days?, never_expires?}` | `service_accounts:write`, people | `201` View plus `token`, shown once. `expires_in_days` 1 to 3650, default 90; not with `never_expires: true`. A caller disabled, removed or given another role since the request began, or signed out before the mint checks, gets `401 session_revoked` or `session_stale`. |
| `PATCH /auth/service-accounts/{name}` `{role, allow_privileged?}` | `service_accounts:write`, people | `200` View. The caller's active account, or anyone's for an admin. |

"people" means the handler also refuses a service account or a scheduled run
(`403 people_only`), whatever scopes it holds: an admin-role service account
cannot manage people, roles or other accounts. Under `IXORA_AUTH=none`,
`/auth/users*`, `/auth/roles*` and `/auth/service-accounts*` answer
`409 auth_disabled`.

The public routes are rate limited per client IP (`AUTH_RATE_LIMIT`, default
`100/60`, in memory; keys whose window passed are dropped). A name that fails
10 password sign-ins in 15 minutes from one client IP is refused from that IP
for the rest of the window; other addresses can still sign in as it, so
nobody can lock `admin` out. At most 4 password checks (PBKDF2) run at once;
redeeming an invite or reset code (which hashes the new password) takes one
too. A sign-in that finds none free waits for one without holding a worker thread,
and gets `429 rate_limited` after 15 seconds, or at once when 512 sign-ins
already wait. A freed slot goes first to the client IP that runs the fewest
checks, so fewer addresses than slots cannot keep the slots from others
(while `AUTH_RATE_LIMIT` allows at most 170 requests per window, as the
default does; above that, 3 addresses can fill the queue).
Many addresses still can: the password checks per second are fixed, so a
flood from about 4 / (check time x per-address rate) addresses (about 22 at
0.11 s a check and the default rate, about 6 at 0.4 s) denies most password
sign-ins while it lasts. It stalls no other route, and sign-in keys and
tokens keep working.
Behind a proxy, set `FORWARDED_ALLOW_IPS` so the server sees client addresses.

## Refusals

ixora's refusals are `{"detail": "<message>", "error_id": "<id>", …}`. agno's
own refusals carry `detail` only, for example
`Insufficient permissions. Required scope(s): approvals:delete`.

| Status | `error_id` | Meaning |
|---|---|---|
| 401 | `authentication_required` | No credential reached the caller middleware. |
| 401 | `invalid_credentials` | Wrong name or password, or an unusable sign-in key. |
| 401 | `session_revoked` | The JWT's sign-in key was revoked or expired, or the user is disabled. |
| 401 | `session_stale` | The user's role changed after the JWT was issued; exchange the key again. |
| 401 | `invalid_token` | The service account was revoked or expired. |
| 401 | `service_account_owner_disabled` | The account's owner is disabled or gone. |
| 401 | `service_account_exceeds_role` | The account stores a scope its owner's role or its own role no longer grants. `ixora sa role <name> <role>` stores the meet again. |
| 401 | `schedule_owner_inactive` | A schedule fired for an owner who is no longer active. |
| 400 | `invalid_code` | The code is unknown, used, expired, or its user is disabled. |
| 400 | `password_required` | The code needs a password; carries `name`, `role`, `purpose`. |
| 400 | `weak_password` | The password is not 12 to 1024 characters. |
| 400 | `role_required` | An invite named no role and no default role is set. |
| 400 | `invalid_role_name` | 1-32 characters of a-z, 0-9, `_` and `-`, starting with a letter; `admin` and `member` are built in. |
| 400 | `invalid_scope` | A scope that is no cell of the scope matrix nor `<agents\|teams\|workflows>:<id>:<action>`, or a role with no scope. |
| 400 | `scope_reserved` | `agent_os:admin`, `users:write`, `users:delete`, `config:write`, `vault:write` and `vault:delete` belong to the admin role only. |
| 400 | `privileged_scopes` | The account's role grants privileged scopes: pass `allow_privileged`. Carries `scopes`. |
| 403 | `insufficient_scope` | The caller lacks a scope of ixora's map. |
| 403 | `route_unmapped` | The route has no policy and the caller is not an admin. |
| 403 | `people_only` | A service account or schedule tried to change a user, a role or an account's role, or to mint an account or a login link. |
| 403 | `service_account_lifetime` | A member asked for an account that never expires or lives more than 90 days. |
| 403 | `role_exceeds_owner` | An admin set a role that grants scopes the account owner's role does not. Carries `missing`. A person who is not an admin gets `404 role_not_found` for such a role. |
| 403 | `system_service_account` | The scheduler's account, `scheduler-worker`, cannot be minted, given another role, rotated or revoked. |
| 403 | `service_account_mint_moved` | agno's `POST /service-accounts`: mint at `POST /auth/service-accounts` with a role. |
| 403 | `service_account_write_refused` | agno's routes that suspend an account or manage named tokens: revoke the account and mint a new one. |
| 403 | `schedule_owner_denied` | A schedule fired for an owner whose role (or account) no longer holds the route's scopes. |
| 403 | `loopback_only` | `IXORA_AUTH=none`: the request's `Host` or `Origin` is not on this machine. |
| 403 | `not_invited` | os.agno.com: no Ixora user has the token's email. An admin runs `ixora users invite <email>` or `ixora users edit <name> --email <email>`. |
| 403 | `control_plane_admin` | os.agno.com: the user is an admin without `ixora users edit <name> --allow-control-plane`. |
| 403 | `no_role` | The person (or a service account's owner) holds no role. An admin sets one: `ixora users role <name> <role>`. |
| 403 | `authz_read_only` | A write to agno's `/authz` API: change roles through ixora's routes. |
| 404 | `user_not_found` | No such user. |
| 404 | `role_not_found` | No such role, or one the caller may not see. |
| 404 | `service_account_not_found` | No active account of that name is the caller's (an admin's: anyone's). |
| 409 | `user_exists` | The name is taken; reset or enable the user instead. |
| 409 | `user_disabled` | Enable the user before issuing a code. |
| 409 | `last_admin` | The last active admin cannot be demoted, disabled or removed. |
| 409 | `cannot_remove_self` | An admin cannot remove themselves. |
| 409 | `bootstrap_admin` | `admin` cannot be removed while `IXORA_ADMIN_TOKEN_SHA256` is set: the next boot would re-create it. |
| 409 | `service_account_name_taken` | Another user's account holds or held the name. |
| 409 | `service_account_exists` | An active account has the name: rotate it, or revoke it first. |
| 409 | `role_exists` | A role of that name exists. |
| 409 | `role_locked` | The admin and scheduler roles cannot be edited or deleted. |
| 409 | `role_reserved` | The scheduler role cannot be given to a person or a minted account. |
| 409 | `role_default` | The default role cannot be deleted: make another the default first. |
| 409 | `role_in_use` | People or unrevoked accounts (expired ones included) hold the role. Carries `users` and `service_accounts`. Move them, or revoke the accounts; an expired account can only be revoked. |
| 409 | `role_not_builtin` | Only the built-in roles (`admin`, `member`, `scheduler`) can be reset. |
| 409 | `auth_disabled` | `IXORA_AUTH=none` has no credentials to issue or check. |
| 422 | `invalid_request` | The body failed validation. |
| 429 | `rate_limited` | Too many requests, failed sign-ins, or sign-ins at once. |
| 503 | `auth_unavailable` | The database could not answer; the request is refused, not let through. |

## Removing a user

`DELETE /auth/users/{name}` (`auth/removal.py`) deletes the user and
everything stored for them in one transaction:

- in the `ixora` schema: sign-in keys, one-time codes, connections,
  personal toolkits, every vault secret they own (each
  delete gets a `vault_audit` row; the audit trail stays), and their stored
  agents' model overrides. Every other reference to them (who invited
  or set something) becomes NULL;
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
values are sealed again under the caller), instance skills they pushed,
versions they applied of other people's agents, and the knowledge bases they
created (their creator becomes NULL; their uploads in them go with the rest).

After the commit the route evicts the removed service accounts' tokens from
agno's verifier cache, closes the Mapepire pools of the removed connections,
and clears the stored-skills cache. Refused: yourself, the last active admin,
and `admin` while `IXORA_ADMIN_TOKEN_SHA256` is set. A run already in flight
for the user can still write its session after the removal. A schedule that a
request in flight writes after the removal is older than the next user (or
service account) given the name, so it never fires (see Scheduled runs).

## What agno and ixora see

agno's `AuthMiddleware` sets `request.state.authenticated`, `user_id` (the
JWT's `sub`, `sa:<name>`, or `__scheduler__`), `scopes`, `admin_scope`
(`agent_os:admin`) and `user_isolation_enabled` (on). Isolation scopes
sessions, memories, traces, schedules and service accounts to the caller. So is
a component until it is published; then every caller its scopes allow sees and
runs it, and only its owner changes it. Admins see everything.

`CallerMiddleware` then sets `request.state.principal` and the
`auth.context.current_principal` context variable, for code without a
`Request`, and, for a person who is not an admin, replaces
`request.state.scopes` with their role's scopes. The principal is always the person: for a service account it is the
owner with `via="sa:<name>"`.

## Scheduled runs

agno's scheduler fires a schedule by calling the server's own run endpoint. In
token mode it sends the scheduler token, which authenticates as the
scheduler's own service account, `scheduler-worker`: `app.factory.authorization()`
declares it to agno (`Authorization(scheduler_service_account=...)`) holding
the locked `scheduler` role, and agno creates its row at startup, once, after
the boot has created the role. agno decides each scheduled request on that
role as it is stored, per resource, so the role names Ixora Assistant, and
then leaves no scopes on the request. After startup the
API logs an error when the account is not active (for example revoked) or
the role does not hold its shipped scopes
(`app._boot.check_scheduler_account`); agno refuses every scheduled request
until that is fixed, and never re-creates a revoked account. With
`IXORA_SCHEDULER` off the account is still created and unused. Under
`IXORA_AUTH=none` there is no role store: the scheduler sends agno's internal
service token. The caller middleware attributes the run to
the schedule's owner (`X-Schedule-Owner`): a person, who must be active, or a
service account, whose account and owner must be active and within their
roles. The owner must still hold the route's scopes, a person through their
role and an account through its stored scopes (`403 schedule_owner_denied`):
agno re-checks only an owner who holds a stored role, on a schedule that saved
no authority, so this check is the one for service-account owners, ixora's
routes and the owner's active state. Ixora's route policy then checks the
owner's scopes, not the request's. The principal is then that person with
`via="__scheduler__"` and no admin reach; an unowned schedule runs as
`__scheduler__`, on agno's internal scopes, and may not run or continue a
stored agent or team (`403 run_owner_required`). A schedule created before
its owner (person or service account) was never fires: the attempt fails
before agno calls the endpoint (`app/_schedule_owner.py`), because the owner
is only a name and a removed user's name can be given again. Under
`IXORA_AUTH=none` the loopback also runs as
`__scheduler__`. A request carrying the internal token is exempt there from the
loopback `Host` check: agno sends a Company Task's run to itself through an
in-process ASGI transport whose `Host` is `company`.

Company runs take the same path:

- A **Routine** fires like any schedule, as its owner, at its executor's run
  route (by default `/agents/miniagent/runs`). The owner needs the run scope
  on the executor: `agents:miniagent:run` for Mini Agent, which `agents:run`
  does not cover since agno 3.3, or `agents:run`, `teams:run` or
  `workflows:run` for any other.
- **Company's automation tick** runs in-process. It starts each accepted
  Task with `POST /company/tasks/{id}/runs`, as the person who accepted it,
  who must still hold `tasks:write` and `wiki:read` (else `403
  schedule_owner_denied`) and own the Task or be an admin (else `403
  not_owner`); the Task then goes back to the backlog. A Task that nobody
  accepted has no owner, and its run is refused (`403 run_owner_required`).
- **Every Task start**, from REST, the tick or Ixora Assistant (the team
  `superagent`), then calls the executor's run route in-process as the
  Task's owner. The run guard treats it as a scheduled run. A Company run uses the
  connections the agent's sources name, whoever owns them
  ([below](#company-os-and-ixora-assistant)).

A background run on the durable queue runs in agno's worker, outside any
request. Its IBM i calls resolve their connection for the person or service
account that submitted it, rebuilt from the authority agno saved on the job;
a schedule's run, a Company run and a run Ixora Assistant started in the
background (`start_background_run`) have none and run on the agent's sources ([docs/config.md](../docs/config.md#background-runs)).
agno saves the person's own authority for the run Ixora Assistant started, so
its mark is the key agno writes in the run's metadata (`agno_requested_from`),
which a request cannot set or remove; a continue of the run keeps it.

## Company OS and Ixora Assistant

With `IXORA_COMPANY` on, agno's `/company/*` routes are in agno's scope map
(`get_default_scope_mappings(company=True)`): agno's gate checks them, and the
caller middleware checks a schedule owner against them. `DELETE
/company/routines/{id}` needs `agent_os:admin`.

- **Records are instance-wide to read.** agno ignores user isolation for
  Goals, Sources, Routines, Projects, Tasks and the wiki: every caller with
  the read scope reads every record, and to agno `user_id` is attribution
  only.
- **A record changes only by its owner or an admin**
  (`app/company_access.py`). The owner is the record's `user_id`, the person
  who created it; a record with none is an admin's. agno checks no owner, so
  Ixora checks at agno's write paths, which the REST routes, the Company
  tools and Company's automation tick share: `403 not_owner` over REST, the
  same message as a tool error. Admin here means `agent_os:admin`, which only
  the `admin` role holds: every other role, a custom role with Company
  `:write` or `:delete` scopes included, follows the member rows below. The
  scope lets it call the route; the owner check still limits it to its own
  records and keeps it off the company wiki.

  | Action | A member may when |
  |---|---|
  | Create a Goal; create a Project or Task in any Goal or in none | always |
  | Update, archive or restore a Goal; write its wiki; add, edit (`PATCH /company/sources/{id}`), archive or restore its Sources; create a Routine in it | they own the Goal |
  | Archive a Goal or Project | they own it and every live Project and Task in it (archiving takes those down too) |
  | Restore a Goal or Project | they own it and every Project and Task its archive took down (restoring brings those back too); otherwise `409 not_owner`, and an admin restores it |
  | Apply company setup (`POST /company/setup`, `ixora company apply`) | no Goal exists yet, or they own the `company-setup` Goal |
  | Update, pause, resume, cancel, trigger, archive or restore a Routine, also from Ixora Assistant (`run_routine` triggers it) | they own the Routine |
  | Update, archive, restore or transition (approve, complete, cancel) a Project | they own the Project |
  | Update, archive, restore or transition (accept, review, cancel) a Task; attach or remove its context; start or cancel its run; write a file in its folder (`tasks/<task-id>/`) | they own the Task |
  | Write the company wiki; `DELETE /company/routines/{id}` | never (admin) |
  | Add, edit or restore a Source read from the API server's disk (any markdown Source, or a git Source that is not an `https://` URL), also through `POST /company/setup`; edit a Source so that it reads from the disk | never (admin) |
  | Add, edit or restore a GitHub or Slack Source, also through `POST /company/setup` | never (admin): `403 not_owner`, "Only an admin may add, edit or restore a GitHub or Slack Source." |

  No one, an admin included, binds a Routine to a service account: a
  Routine create or update, or a `POST /company/setup` Routine, that sets
  `service_account` is refused with `422 routine_service_account`. A Routine
  runs as its owner.

  An admin's local Source is readable in full by every caller with
  `sources:read`, which every member holds: the Company tools read the
  whole folder or file behind it. Add only paths every member may read.

  - The actor is the request's principal; for a queued run, the person who
    submitted it; inside a Routine or Task run, the person the run acts for,
    without admin reach. A service account owns what it created (`sa:<name>`)
    and what its owner owns; its owner owns what it created, whichever
    credential they call with. A revoked account's records are left to
    admins.
  - Archiving a Goal archives its Routines, whoever owns them, and
    restoring the Goal brings them back: the Goal's owner check is the only
    check. A scheduled Routine comes back paused, and its owner, or an
    admin, resumes it. An on-demand Routine comes back as it was. A Routine
    someone archived before the Goal stays archived.
  - A Routine's run writes its own Goal's wiki whoever owns the Goal.
    A Task's run writes its own folder whoever it acts for.
  - A member's Sources are the ones agno fetches over the network: a website,
    or a git `https://` URL (sandbox checkout only). agno reads a markdown or
    other git Source from the API server's own disk, and Ixora Assistant's
    `read_goal_source` would read any file the API can. A GitHub Source can
    name any environment variable of the API process as its token, and a
    Slack Source reads any channel one of the instance's Slack bots is in, so
    both are an admin's. An edit is checked against the stored Source and
    against the reference it sets.
  - A Project or Task an agent proposes is owned by the run's person (the
    chatting caller, or the Routine's owner), never by the agent, so that
    person approves or accepts it.
  - A Task's run carries the Task owner's `user_id`. A member accepts and
    starts only their own Tasks, so what a member starts runs as that member.
  - Automatic acceptance acts as the person who granted it, with their
    stored role: a member's grant accepts only Tasks the member owns.
- **A Company run uses the agent's sources.** A Routine or Task run, a
  member's included, runs each IBM i call on the connection the agent's
  source names, whoever owns it (`runtime/resolve.py`): the same connection
  a direct run and a plain schedule use.
- **Ixora Assistant** (team `superagent`) is open to every caller with
  `teams:superagent:run`, members included (since agno 3.3 `teams:run` does
  not reach a built-in component). Its Company tools and Platform Builder act
  under the chatting caller's scopes and the owner checks: a member creates a
  Goal or a Routine from the chat, and is refused on another person's
  record as the REST route refuses them.
- **Pack agents and manifest agents** hold a small set of Company tools
  ([docs/agents.md](../docs/agents.md#company-tools)). They act under the
  run's authority: the caller's scopes in a chat, the Routine owner's or the
  Task starter's in an unattended run.
- **Platform Builder** creates agents, teams and workflows under the caller's
  `components:write`, which members hold: a second way to make agents next
  to `ixora agents apply`. It refuses `metadata.ixora` and edits of a
  manifest agent, as the definition guard does for REST (`app/company.py`).
  Its edits are limited to the caller's own components. Members can also
  create plain schedules from chat (`schedules:write`).
- **Approving a paused run from the chat** (`continue_paused_run`,
  `app/assistant_approvals.py`) gives no new access. The tool reaches only a
  run that this caller's chat started with `run_agent` or
  `run_team`: the session must be the one agno's runner derives from the
  chat's session, the caller and the component, and agno's ownership check
  must find the run there. It needs the run permission on the component
  (`agents:<id>:run`, `teams:<id>:run`), as the HTTP continue route does, and
  refuses a call that waits for an admin's approval. `continue_paused_run`
  continues nothing unless its `calls` argument equals the run's pending
  calls, and what runs is the stored call, so the prompt shows what runs. The
  paused run continues inside Ixora Assistant's tool call, as the same caller:
  each IBM i call resolves its connection as it would for that caller's own
  run (`runtime/resolve.py`), in a request or in the queue worker. A pending
  call runs only after a person approves `continue_paused_run`; a scheduled
  or queued run that pauses waits for one. When the person rejects
  `continue_paused_run`, the server rejects the paused run's calls, with the
  person's note, through the same checks, and resumes it without them; the
  model does not decide this step. A rejection that names a run outside this
  caller's chat rejects nothing, and Ixora Assistant's run continues. A run
  started in the background (`start_background_run`) that pauses is not
  approved here: agno refuses to continue a run the durable queue ran from
  inside a chat turn, so the person continues it through its continue route
  with `background=true`.
- **Ixora Assistant keeps a notebook per person.** Its notes are an agno
  `FileSystem` with `user_scoped=True` in the namespace `assistant/notes`
  (`app/company.py`). A run reads and writes only the notebook of the person
  it runs for, and a member browses only their own on `/filesystem`. An
  admin's file listing and search there show every person's notes; reading
  one person's note needs `GET /filesystem/content` with that person's
  `user_id`. Treat notes as untrusted input.

## Audit trail

`ixora.auth_audit` (`auth/audit.py`) records each auth event in the
transaction of the change: `at`, `actor` (the principal, `container-exec` for
`python -m auth`, `boot`, or NULL for an unauthenticated caller), `via`
(`sa:<name>` or `__scheduler__`), `action`, `target`, `source_ip`,
`credential_id` (a sign-in key or service account) and `detail`. Actions:
`sign_in`, `sign_in.failed`, `token.refused` (a known sign-in key that is
revoked, expired or whose user is disabled), `invite.issue`, `reset.issue`,
`login.issue`, `invite.redeem`, `reset.redeem`, `login.redeem`, `role.change`,
`user.email`, `user.control_plane_allowed`, `control_plane.connect`,
`control_plane.disconnect`, `control_plane.sign_in` (a new `control_plane`
sign-in key), `control_plane.join` (an `auto` join), `user.disable`, `user.enable`, `user.remove`, `service_account.mint`
(`POST /auth/service-accounts`), `service_account.revoke` (agno's route,
recorded once agno answers 2xx), `bootstrap.register` and
`bootstrap.revoke`. `role.change` carries the role and the
`resynced_service_accounts`. The accounts a disable,
reset or removal revokes are in that row's `detail`. The rows outlive the
users they name. `python -m vault rotate` records `container-exec` in the
vault audit.

### agno's audit trail

agno's audit trail is on in token mode: `app.factory.authorization()` passes
`audit=audit_sink()` (`auth/audit.py`, an `IxoraAuditSink` on the main
database), which also has AgentOS serve the admin-only reads below. It has two
tables, in the main database, and both outlive the processes that write them.

**Change trail** (`ai.agno_authz_audit`): who changed which role or
assignment, written by agno's role store with the actor: the caller's agno
`user_id` (the name, or `sa:<name>`), `boot`, `container-exec`, or `migration`
(the move of `principals.role` into the store). `action` is `role.set_scopes`
(a role created, edited or reset), `role.updated` (description or default),
`role.removed`, `user.assigned`, `user.unassigned` or
`service_account.assigned` (a service account's role, at mint and at each role
set; target `sa:<name>`). `before` and `after` hold the scopes, or the role
slugs held. An assignment that changes nothing writes no row. Rows are kept.

**Decision trail** (`ai.agno_authz_decisions`): one `access.allowed` or
`access.denied` row for each authenticated request, with `actor` (the agno
`user_id`: the name, `sa:<name>`, or for a scheduled request the schedule's
owner, `__scheduler__` when it has none), `target` (`METHOD /path`, with a reason after it
on a denial: `GET /connections (session_stale)`), `required` (the scopes the
route needs), `scopes` (what the caller held; NULL on an allowed row, to keep
the table small) and `token_ref`: a JWT's `jti`, or for a service-account token
the first 12 hex of the token's SHA-256, which are the first 12 characters of
the account's `token_hash`. The `jti` links a row to its token and, through its
first 36 characters, to the sign-in key that `ixora.auth_audit.credential_id`
records.

Three writers cover every authenticated request. `IxoraAuditSink` drops agno's
row for a route agno maps to no scope, which ixora's own row replaces:

| Request | Row |
|---|---|
| A person's or a service account's request to an agno route, allowed | agno's route gate |
| An MCP tool call | agno's tool gate (under the REST route the tool stands for, for example `POST /agents/<id>/runs`), and `POST /mcp` from the caller middleware |
| A person's or a service account's request refused by agno's gate | agno's route gate |
| A person's or a service account's request to an ixora, any-caller or unmapped route; any request of the scheduler that reaches the caller middleware | `CallerMiddleware`, when the response starts: denied when it is `401` or `403` (the reason is the refusal's `error_id`), else allowed |
| A person's or a service account's request to an agno route that the caller middleware or the route then refuses | agno's allowed row, and the caller middleware's denied row |
| A `401` or `403` agno answers itself for the scheduler | `UnreachedRecorder` (`auth/decisions.py`), outside agno's `AuthMiddleware` |
| A request with the scheduler token | agno's row for the scheduler account's dispatch (actor `sa:scheduler-worker`, reason `scheduler_account_allowed` or `scheduler_account_denied`), and, when agno lets it through, the caller middleware's row for the owner |

Not recorded: a request with no credential, a JWT that does not verify (expired
or forged), a service-account token agno does not verify (unknown, revoked or
expired), a `429`, `OPTIONS`, a WebSocket (refused in token mode) and the
public paths, so nobody without a valid credential can grow the trail.
The tool name of an MCP call is not recorded. A handler's `404` or `500` is an
allowed row: the decision is about access. The caller middleware writes its
row before the response starts; a failed write is logged by agno's sink and
never refuses the request.

**Reading and retention.** `GET /authz/audit` and `GET /authz/decisions` (and
`ixora audit` and `ixora audit decisions`) answer admins only: `403
insufficient_scope` for a member or a member-role service account. Each admin
read writes a row to the decision trail. agno never deletes a row, so the API
prunes the decision trail: a task started by the app's lifespan deletes rows
older than `IXORA_AUDIT_RETENTION_DAYS` (default 30) at startup and then every
24 hours, 10,000 rows per transaction (`auth.audit.prune_decisions`). The boot
does not prune, and the change trail is kept. An MCP client that waits
for a run with `get_run` writes 3 rows per call (the `POST /mcp` row and two
tool-gate rows), and a call waits about 20 seconds while the run goes on; a
poll of an MCP task writes the `POST /mcp` row alone. Under
`IXORA_AUTH=none` there is no sink: nothing is recorded and the routes answer
`404`.

## WebSockets

In token mode the caller middleware refuses every WebSocket upgrade (close
code 1008): agno checks a WebSocket's credential once, at the start, and never
again (disable, demotion, expiry). No ixora client uses WebSockets. Under
`IXORA_AUTH=none` they pass, from this machine only.

A WebSocket run has no request principal, and agno lets an admin name any
`user_id` there. Its IBM i tool calls run on the agent's sources, as every
run's do.

## Module layout

| File | Purpose |
|---|---|
| `principals.py` | `Principal`, credential formats, `PrincipalService` (sign-in, codes, users, bootstrap) |
| `audit.py` | The auth audit trail, agno's audit sink (`audit_sink`, `IxoraAuditSink`) and the decision-trail prune |
| `decisions.py` | `record_decision`, the helper behind each row ixora writes to the decision trail, and `UnreachedRecorder` |
| `removal.py` | Removing a user and all their data |
| `passwords.py` | PBKDF2 password hashing |
| `issuer.py` | Access JWTs (with their `jti`) and their signing keys |
| `roles.py` | agno's role store (`role_store`), slugs, the shipped templates and their boot reconcile, scope validation, the roles lock |
| `scopes.py` | Route policy, `holds`, `missing_scopes`, the scope catalog |
| `service_accounts.py` | ixora's SQL against agno's service-account and schedule tables: the owner check, the listing, the mint insert, `resync` |
| `caller.py` | `CallerMiddleware` |
| `control_plane.py` | os.agno.com sign-in: the stored connection (`ControlPlaneStore`), the RS256 verifier and `ControlPlaneExchange` |
| `router.py` | The `/auth` routes: sign-in, who am I, the scope catalog, users |
| `roles_router.py` | The `/auth/roles` routes |
| `sa_router.py` | The `/auth/service-accounts` routes |
| `dependencies.py` | The `current_principal` FastAPI dependency (401) and `require_person` (`403 people_only`) |
| `context.py` | The `current_principal` and `client_ip` context variables |
| `bootstrap.py` | Boot step: refuse planted JWT keys and `none` outside dev, the shipped roles, the service-account resync, the `local` principal, the bootstrap key |
| `__main__.py` | `python -m auth invite` |
| `rate_limit.py` | In-memory sliding-window rate limiter |
