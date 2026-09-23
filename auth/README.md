# Authentication

Every request to an ixora instance is made by a **principal**: a named user
(`^[a-z0-9][a-z0-9._-]{0,63}$`) with the role `admin` or `member`. A principal
owns its access tokens, its stored IBM i connections, and their passwords.
Revoking a token never touches what the principal owns.

## Modes

One setting, `IXORA_AUTH`:

| Value | Behaviour |
|---|---|
| `token` (default) | Every request needs `Authorization: Bearer ixp_…`, WebSocket handshakes included. The token's principal is the caller. |
| `none` | Local development only. Every request runs as the built-in admin `local`, with no token. The name `local` is reserved for this. |

Exempt from authentication: `/health`, `/healthz` (also under each mount
prefix `app.multi_main` configures, such as `/full/health`), `/docs`, `/redoc`,
`/openapi.json`, `/favicon.ico`, and `OPTIONS` requests. Only these exact
paths: `/agents/health` is an agent id, not a liveness probe.

## Access tokens

`ixp_` + 32 random bytes in base62 (43 characters) + a CRC32 checksum in
base62 (6 characters): 53 characters. The prefix makes tokens easy to find
with secret scanners. The checksum lets the server refuse a mistyped token
without a database lookup.

- Only the SHA-256 of a token is stored, with its first 12 characters kept
  for display. A new token is returned once, when it is created.
- Tokens expire after 90 days by default. An admin may choose another expiry
  or none.
- A token stops working when it is revoked, when it expires, or when its
  principal is disabled.
- `last_used_at` is recorded at most once every five minutes per token.
- Requests are rate limited per client IP and per token (`AUTH_RATE_LIMIT`,
  default `100/60`, in memory).

## The first admin

- **ixora CLI (laptop stacks):** the CLI generates the admin token, keeps it,
  and passes only its SHA-256 to the container as `IXORA_ADMIN_TOKEN_SHA256`.
  At boot, if no token with that hash exists yet, the server creates the
  principal `admin` and registers the hash (label `bootstrap`, no expiry). A
  restart with the same hash changes nothing, and a revoked bootstrap token
  stays revoked. Only the configured hash is a bootstrap token: `admin`'s
  other active `bootstrap` tokens (an earlier install's) are revoked at boot,
  and the log says how many.
- **Operators without the CLI** run this inside the API container:

  ```bash
  python -m auth mint-admin [--name admin]
  ```

  The token is printed once on stdout and does not expire.

In `token` mode, a boot with no `IXORA_ADMIN_TOKEN_SHA256` and no admin holding
an active token logs a warning naming `python -m auth mint-admin`: until then
nobody can administer the instance.

An admin then mints tokens for other people:

```bash
ixora tokens create --user alice [--role member|admin] [--expires-in-days N | --no-expiry]
```

## Routes

| Route | Who | Result |
|---|---|---|
| `GET /auth/me` | anyone | `{name, role, token: {id, label, prefix, expires_at} \| null, default_connection: name \| null}` |
| `POST /auth/tokens` `{user, role?, label?, expires_in_days?}` | admin | `201 {token, id, user, role, prefix, expires_at}`. Creates the user (role `member` by default) if it does not exist. A role different from an existing user's, or a disabled user, is `409 principal_conflict`. `expires_in_days: null` never expires. |
| `GET /auth/tokens?user=` | admin | Token metadata, never tokens or hashes. |
| `DELETE /auth/tokens/{id}` | admin, or the token's own principal | `204`. `404 token_not_found` for a token the caller may not see. |

Refusals, here and in every ixora route, are `{"detail": "<message>",
"error_id": "<code>"}`: `authentication_required` or `invalid_token` (401),
`admin_required` (403), `rate_limited` (429), and `invalid_request` (422) for a
body that fails validation.

## What agno and ixora see

For each authenticated request the middleware sets:

| `request.state` | Value |
|---|---|
| `principal` | The `Principal` (also in the `auth.context.current_principal` context variable, for code without a `Request`). |
| `user_id` | The principal's name. agno attributes sessions and memories to it. In `none` mode it is left unset, so agno uses the client's `user_id`. |
| `scopes` | `["admin"]` for admins; `["agents:run", "teams:run", "workflows:run"]` for members. |
| `admin_scope` | `"admin"`, the scope name agno treats as admin. Admins read across users and may run in any user's session. |

agno's user isolation stays off. Since agno 3.0, a session accepts runs only from
the `user_id` that created it, unless the caller is an admin.

## Scheduled runs

agno's scheduler fires a schedule by calling the server's own run endpoint over
loopback. It authenticates with the internal service token that agno stamps on
the app at startup. The middleware admits that call as the synthetic principal
`__scheduler__`, which has no database row and holds agno's internal service
scopes. The run is attributed to the schedule's owner, taken from the
`X-Schedule-Owner` header. The owner must still be an active principal;
otherwise the run is refused with `401`. An unowned schedule runs
unattributed. Under `IXORA_AUTH=none` the loopback is `__scheduler__` too,
not `local`: a scheduled run uses bindings only, never a default connection.

## Module layout

| File | Purpose |
|---|---|
| `principals.py` | `Principal`, token format, `PrincipalService` (issue, authenticate, list, revoke, bootstrap) |
| `middleware.py` | `IxoraAuthMiddleware`: modes, exempt paths, scheduler loopback, rate limits |
| `router.py` | `/auth/me` and `/auth/tokens` |
| `dependencies.py` | `current_principal` (401) and `require_admin` (403) FastAPI dependencies |
| `context.py` | The `current_principal` context variable |
| `bootstrap.py` | Boot step: the `local` principal (`none` mode) and the bootstrap admin token |
| `__main__.py` | `python -m auth mint-admin` |
| `rate_limit.py` | In-memory sliding-window rate limiter |
