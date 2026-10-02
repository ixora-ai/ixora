# Security model

This page states what each layer of ixora's access model guarantees, the mechanism behind each guarantee, and the known limits. It covers token mode (`IXORA_AUTH=token`, the default). For the reasons behind each design choice, see [DECISIONS.md](../agent-runtime/DECISIONS.md). For the vault's own threat model, see [vault.md#threat-model](../agent-runtime/vault.md#threat-model).

Related pages:

- [authentication.md](authentication.md): principals, credentials and the request lifecycle
- [connections.md](connections.md): the connection lifecycle and how a tool call picks a connection
- [vault.md](vault.md): key placement, rotation, backup and compromise response
- [auth/README.md](../../auth/README.md): the route table, refusal ids and module layout

## Trust boundaries

- **Client to API.** Every bearer credential travels in the `Authorization` header: sign-in keys (`ixp_`), access JWTs and service-account tokens (`agno_pat_`). Passwords and one-time codes (`ixc_`) are sent only in the body of `POST /auth/login`. ixora sets no cookies and has no session auth. Browsers never attach an `Authorization` header cross-origin, so `CORS_ORIGINS=*` can echo any origin with `allow_credentials=True` without granting a hostile page anything (`app/cors.py`). Adding a cookie credential would end this premise. Deployments that need origin lockdown set an explicit `CORS_ORIGINS` list.
- **API to Postgres.** Postgres holds only hashes of keys and codes, PBKDF2 password hashes, and vault ciphertexts. Encryption runs in the API process, not in pgcrypto, so neither keys nor plaintext appear in SQL text, `pg_stat_activity` or database logs.
- **API to IBM i.** The API opens `wss://` connections directly to each Mapepire daemon, with no proxy (`HTTP_PROXY`, `HTTPS_PROXY` and `NO_PROXY` are not used). Every job checks the pinned certificate fingerprint after the TLS handshake and before the WebSocket upgrade request, which is the request that carries the IBM i password (`mapepire/connection.py`). A mismatch stops the connection before the password is sent.
- **API process and key file.** Both are fully trusted. An attacker who can read the API's memory or the vault key file (`IXORA_VAULT_KEY_FILE`) holds every secret the vault protects and every JWT signing key. That attacker is out of scope.

## Identity guarantees

- **Only hashes are stored.** Sign-in keys and one-time codes are stored as SHA-256 (`sign_in_keys.token_hash`, `one_time_codes.code_hash`). Passwords are stored as PBKDF2-HMAC-SHA256 with 600,000 iterations. A database leak yields no usable credential.
- **Malformed credentials never reach the database.** Keys and codes carry a CRC32 checksum. A mistyped or malformed value is refused before any lookup (`auth/principals.py`).
- **Sign-in failures are uniform.** A wrong password, an unknown user, a disabled user and a user with no password all return `401 invalid_credentials` after the same PBKDF2 work, because a dummy hash is checked when there is no real one (`auth/passwords.py`). The response does not reveal which names exist.
- **Revocation applies on the next request.** Agno verifies the JWT signature, and then `CallerMiddleware` checks the database on every request. The JWT's `sid` must name an unrevoked, unexpired sign-in key that belongs to `sub`, and the user must be enabled (else `401 session_revoked`). The user must hold a role (else `403 no_role`), and the role in the claims must equal the current role in agno's role store (else `401 session_stale`). Logging out, disabling a user and changing a user's role therefore take effect without waiting for the 15-minute JWT to expire, and an edit to a role's scopes applies on the next request.
- **Service-account tokens are bounded by their owner.** On every request the account must be unrevoked and unexpired (`401 invalid_token`), its owner must exist and be enabled (`401 service_account_owner_disabled`) and hold a role (`403 no_role`), and every scope it stores must still be granted by the owner's current role (`401 service_account_exceeds_role`).
- **Auth fails closed.** A database error during principal resolution returns `503 auth_unavailable`. The request is never let through without a resolved principal.
- **Unmapped routes are admin-only.** A route with no ixora or agno scope mapping returns `403 route_unmapped` to every non-admin (`auth/scopes.py`, `auth/caller.py`). A new route is closed until someone maps it.
- **No external JWT key can be planted.** JWT signing keys are derived by HKDF from the vault keyring, so there is no separate JWT secret. In token mode the boot stops if `JWT_VERIFICATION_KEY` or `JWT_JWKS_FILE` is set (`auth/bootstrap.py`). `OS_SECURITY_KEY` is ignored (`os_security_key=None` in `app/factory.py`). The vault refuses all three as instance-secret names (`vault/env.py`), so a stored secret cannot inject them at the next boot.

## Authorization guarantees

- **Roles live in agno's role store.** Each person holds one role; a role is a list of allow-only scopes (`auth/roles.py`). Only ixora's routes and boot write roles and assignments; agno's `/authz` API is read-only (`403 authz_read_only`) and admin-only to read. Admin reach comes from the request's scopes, not the role: an admin's access JWT carries `agent_os:admin`, and an admin's service account without it has no admin reach.
- **Admin-equivalent scopes stay with the admin role.** `agent_os:admin`, `users:write`, `users:delete`, `config:write`, `vault:write` and `vault:delete` cannot be put in a role. The shipped `member` role has no `users:*`, `vault:*` or `config:write` scope, so the `/auth/users*`, `/secrets*`, `/vault/*` and model-provider routes are admin-only.
- **An instance always keeps an admin.** The last active admin cannot be demoted, disabled or removed (`409 last_admin`). Each of these takes a Postgres advisory lock (`auth.roles.ROLES_LOCK_KEY`) before the check, so two concurrent changes to the last two admins cannot both pass. The `admin` role is locked to `agent_os:admin`.
- **Service-account scopes are capped by the owner's role.** The per-request check above refuses any account whose stored scopes the owner's role no longer grants. A role change revokes nothing. Disabling a user revokes all of their accounts.
- **Service-account names are never reused across owners.** `POST /service-accounts` refuses a name any other owner has ever held, revoked accounts included (`409 service_account_name_taken`). An account's agno identity is `sa:<name>`, so a new owner cannot inherit another owner's sessions, memories or schedules through a recycled name. Only people can mint accounts (`403 people_only`).
- **Per-user isolation comes from agno.** AgentOS runs with `user_isolation=True`. Sessions, memories, traces, schedules, components and service accounts are scoped to the caller's agno user id (the principal name or `sa:<name>`). Admins see everything.

## IBM i guarantees

- **Every tool call runs as a stored user profile.** No shared IBM i credential exists in the environment. Each call runs on a connection whose owner signed on with its user profile and password when adding it.
- **Only a connection's owner can bind it.** `PUT /agents/{id}/bindings` refuses another principal's connection (`403 connection_not_owned`), admins included. Nobody can make an agent run under someone else's stored password.
- **Bindings record consent to a tool surface.** A binding stores a hash of the agent's tools, IBM i dependencies and toolkits. When anyone other than the connection's owner changes that surface (an apply, a rollback, a Studio edit), the binding no longer covers the agent, the slot reads as unbound, and any override lapses with it. An apply or rollback by the connection's owner extends the binding.
- **The slot comes from the stored definition.** A tool's profile slot is read from the stored agent object, never from caller-supplied `dependencies`, so a caller cannot reroute a tool to a different slot.
- **Unattended runs use bindings only.** Scheduled runs, WebSocket runs and any run whose `user_id` does not name the request's principal never fall back to a default connection (`runtime/resolve.py`, `run_caller`). A binding whose connection owner is disabled refuses with `connection_owner_disabled`. Before agno loads the agent, the run guard (`runtime/guard.py`) refuses an unbound run (`409 profile_unbound`), and refuses a scheduled run, or a schedule being created or re-pointed, whose agent, or an IBM i agent of a code-defined team or workflow, has an unbound slot (`409 bindings_required`).
- **Each connection sets a JDBC access floor.** Every Mapepire job carries the connection's JDBC options, and `access` is always set (default `read call`; allowed values `read only`, `read call`, `all`). On agent tool calls, SQL from `run_sql` and YAML tools also passes a lexical read-only gate (`agents/tools/ibmi/preflight.py`): `read call` allows `CALL`, `read only` does not. `access=all` skips the gate.
- **Authority checks are advisory.** The `requires` checks on bind, apply and diff report findings and the command that grants each missing authority (`GRTOBJAUT`, `CHGUSRPRF`, `CHGFCNUSG` or `GRANT`) but never block (`runtime/authority.py`). When the checked profile holds `*ALLOBJ`, every object check passes, and the response notes that the findings say nothing about least privilege.

## Secret guarantees

- **Secrets are bound to where they are sent.** The vault seals each value with AES-256-GCM. The associated data binds the ciphertext to its row id, owner, kind and name, plus the fields that decide its destination: host, port, user and pinned TLS fingerprint for a connection password; toolkit id, header name and URL for a toolkit header; provider id, name and effective base URL for a model provider key. Services decrypt with their own row's copy of those fields. A row edited in SQL to redirect a secret fails to decrypt (`409 credential_unreadable`) before anything is sent.
- **The boot never orphans secrets.** A key file is generated only when the file is missing and the vault is empty. A missing key file with stored secrets, or a key file that lacks a key id a stored secret uses, stops the boot (`vault/boot.py`).
- **Every operation is audited.** Each create, update, reveal, delete and rotation writes an `ixora.vault_audit` row with the principal, `via`, agent, run, purpose and outcome.
- **Plaintext is masked in logs.** Every value the vault stores or reveals, 4 characters or longer, is replaced with `********` in every log record the process writes (`vault/redact.py`).

The full threat table is in [vault.md#threat-model](../agent-runtime/vault.md#threat-model).

## Known limits

- **WebSocket runs skip the per-request checks.** `CallerMiddleware` passes WebSocket traffic through, and agno authenticates it in band. For up to one JWT lifetime (15 minutes), a revoked sign-in key or a disabled user can still run over a WebSocket. Such runs have no request principal, so their IBM i calls use bindings only. No ixora client uses WebSockets.
- **Rate limiting is best effort.** The per-IP limit and the per-name lockout are kept in memory per process and reset on restart. Behind a proxy, set `FORWARDED_ALLOW_IPS` or every client shares the proxy's address. Limits: [authentication.md → Rate limiting](authentication.md#rate-limiting).
- **A rotated service-account name can carry an old token in `app.multi_main`.** The handling instance evicts revoked tokens from agno's verifier cache at once. Other mounted instances keep a cached verification for up to 30 seconds. `CallerMiddleware` still refuses a revoked account there, because it looks the account up by name among unrevoked accounts. The exception is a rotation: when the owner mints a new account with the revoked account's name inside that window, the old token resolves to the new account on the other instances until its cache entry expires.
- **A run in flight survives user removal.** A run already executing for a user can still write its session after `DELETE /auth/users/{name}` commits.
- **Exploration's read-only rule guards the assistant, not against the owner.** `POST /connections/{ref}/explore` caps job access at `read call` and checks caller SQL against a SELECT/WITH/VALUES-only rule and a deny-list. It prevents a building assistant's mistakes. The connection's owner already holds the password and can do anything the profile allows.
- **`access=all` disables the statement gate.** A connection with `access=all` opens writes at the JDBC level and skips the lexical read-only gate on agent tool calls. The IBM i profile's own authority is then the only limit.
- **A wrong key file against an empty vault is accepted.** With no stored secrets there is nothing to check the key against, so the boot does not detect it. Secrets stored afterwards are sealed with that key, and a later restore of a database dump sealed with the intended key stops the boot at the key-id check.
- **Key rotation does not change the secrets.** Rotation re-encrypts ciphertexts under the new key. The plaintext passwords and keys stay the same, and old database backups stay decryptable with the old key. After a suspected key compromise, change the underlying secrets too.
- **The vault audit has no read surface.** No route or CLI command reads `ixora.vault_audit`. Review it with SQL.
- **External password changes are detected late.** A password changed on the IBM i outside ixora is detected only when a sign-on fails. Pooled jobs that are already signed on keep running until they fail or are closed.

## IXORA_AUTH=none

`IXORA_AUTH=none` turns authentication off: every request runs as the built-in admin `local`, and none of the identity and authorization guarantees above apply. It is for local development only, and a CLI stack cannot be switched to it. Behaviour: [authentication.md → `IXORA_AUTH=none`](authentication.md#ixora_authnone).
