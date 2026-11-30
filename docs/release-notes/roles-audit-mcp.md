# Roles, an audit trail and a role-bound MCP surface

_Superseded in v1: an internal note between v1-dev builds, kept for history. It is not an upgrade path. v1 is a clean install from the 0.x preview: see [v1.md](v1.md)._

Ixora moves to agno 3.1. Roles live in agno's role store and apply on the next request. Service accounts hold a role. agno's audit trail is on, and only admins read it. `/mcp` serves 12 tools under a per-instance name, and `ixora mcp add` connects a client. An instance that already runs a v1-dev build upgrades in place: one boot of the new image migrates the data, and nobody loses a role.

## What changed

- **Roles.** agno's role store (`ai.agno_authz_*`) holds each person's role and each role's scopes. `admin` is locked and holds `agent_os:admin`. `member` is editable and is the default for invites. Admins create more with `ixora roles create`. A role edit applies to every holder on their next request, with no new sign-in. `ixora.principals.role` is gone. Details: [docs/auth/authentication.md → Roles](../auth/authentication.md#roles).
- **Tokens.** An access JWT carries no scopes except an admin's `agent_os:admin`, and every JWT carries a `jti`.
- **Service accounts.** Each account holds a role: `ixora sa create <name> --role <role>`, and `ixora sa role <name> <role>` to change it. Its stored scopes are what both its role and its owner's role grant, and they follow every role edit and every change to the owner's role. A role change revokes no account. An account reads and runs the published agents, teams and workflows its role reaches, its owner's included, and changes only the components it created. `ixora sa create --scope`, `ixora sa scopes` and agno's own `POST /service-accounts` are gone (`403 service_account_mint_moved`).
- **Audit trail.** agno's change trail (who changed which role or assignment) and decision trail (the outcome of each authenticated request, including each MCP tool call) are on, in Postgres. Admins read them with `ixora audit` and `ixora audit decisions`, or `GET /authz/audit` and `GET /authz/decisions`. A member gets `403`. The decision trail keeps `IXORA_AUDIT_RETENTION_DAYS` days. Details: [auth/README.md → Audit trail](../../auth/README.md#audit-trail).
- **MCP.** `/mcp` serves 12 tools (agno's eight built-ins and four async tools) under the server name `ixora`, or `ixora-<name>` per instance, with instructions. `IXORA_MCP_ALLOWED_HOSTS` is removed. `ixora mcp add <client> --role <role>` mints a role-bound account and prints the client's configuration ([docs/auth/operations.md → Connect an MCP client](../auth/operations.md#connect-an-mcp-client)).
- **Stored components.** A stored agent or team cannot set `filesystem`, `offload_tool_results` or `save_response_to_file`, and a stored agent, team or workflow cannot name a `db` other than the instance database (`400 config_refused`; a stored row that has them loads without them, on the instance database).
- **Drafts.** `GET /agents/{id}/runtime`, `GET` and `PUT /agents/{id}/bindings`, `PUT /agents/{id}/model`, `GET /agents/{id}/versions`, `POST /agents/{id}/versions/{v}/current` and `DELETE /agents/{id}` answer `404 agent_not_found` for another caller's draft, as agno's own routes do. A run of another caller's draft is agno's `404`, never `409 profile_unbound`. A schedule aimed at another caller's draft (`POST /schedules`, or a `PATCH /schedules/{id}` of its endpoint or method), or a `PATCH` of another caller's schedule, is agno's to answer, never `409 bindings_required`. `GET /agents/{id}/versions` lists a published agent's draft versions only to its owner and admins, as agno's `GET /components/{id}/configs` does. Before, any caller who could read agents saw a draft's version, git source and slots there, and the rollback, archive, run and schedule routes told them it existed.
- **Schedules in the runtime view.** `GET /agents/{id}/runtime` and `GET /agents:runtime` list the caller's own schedules of the agent, as `GET /schedules` does; an admin's list every one. Before, any caller who could read an agent saw every caller's schedules of it, a service account its owner's included.
- **Workflow sessions.** A workflow run's session is stored, its state and metadata masked as an agent's are. Before, every workflow session write failed (agno logged `Error upserting session into db`), so neither the session nor its steps' runs were stored.
- **Per-agent roles.** `GET /agents:runtime` (`ixora agents list`) lists the agents a role or a service account may read through per-agent scopes (`agents:<id>:read`). It answered `403` for such a caller before. A caller who may read no agent still gets `403`.
- **Agent filesystems.** agno 3.1 mounts `GET /filesystem/files`, `/entries`, `/content` and `/search` on every instance. No Ixora agent has a filesystem, so every caller gets `403 filesystem_disabled`, admins, members and service accounts alike. agno's handlers never run.
- **API shapes.** `PATCH /auth/users/{name}` answers `resynced_service_accounts` where it answered `revoked_service_accounts`. `service_account_exceeds_owner` is `service_account_exceeds_role`. `python -m auth invite --role` takes any existing role.

## Environment variables

| Status | Variable |
|---|---|
| Removed | `IXORA_MCP_ALLOWED_HOSTS`. A leftover value is ignored: delete it from the Railway service. The OpenShift chart no longer sets it. |
| New, optional | `IXORA_AUDIT_RETENTION_DAYS` (default 30, 1 to 3650) |

Full reference: [docs/config.md](../config.md#authentication).

## Upgrade a running instance

**Before.** Back up the database. The first boot drops `ixora.principals.role`, so the previous image cannot boot against the migrated database. Rolling back means restoring this backup.

- OpenShift: `oc exec <postgres-pod> -- pg_dump -U <db-user> -d <db-name> -Fc > ixora-pre-roles.dump`
- Railway: `pg_dump -Fc "$DATABASE_PUBLIC_URL" > ixora-pre-roles.dump`

**Deploy overlap.** Railway starts the new container before it stops the old one. After the new container's boot drops the column, the old container answers authenticated requests with `503 auth_unavailable` until the switch-over, about one boot. The OpenShift chart uses the `Recreate` strategy, so there is no overlap.

**First boot** holds the boot lock and finishes before the API serves:

1. agno's six authorization tables are created in `ai`: `agno_authz_policy`, `_grouping`, `_roles`, `_users`, `_audit` and `_decisions`.
2. The `ixora` schema sync runs in one transaction. It creates `ixora.role_templates` and `ixora.service_account_roles`, copies each person's role into `ai.agno_authz_grouping` as `role:admin` or `role:member` (one `user.assigned` row on the change trail each, actor `migration`), and drops `principals.role`.
3. `bootstrap_auth` creates `role:admin` and `role:member` (actor `boot`), records the template version, resyncs role-bound service accounts (none yet), and registers or revokes the bootstrap key as before.
4. AgentOS starts with roles. `/authz` is mounted, read-only, and readable only by admins. The prune task starts with the app and deletes nothing on an empty table.

**What people see.**

- **People.** Everyone keeps their role.
- **Access tokens issued before the upgrade.** They carry the old scope bundle and no `jti`. They stay valid for up to 15 minutes and decide as before. The CLI and the UI exchange their sign-in keys again on their own.
- **Existing service accounts.** They keep their stored scopes and work unchanged. `ixora sa list` shows their role as `-`. Their owners bind them with `ixora sa role <name> <role>`, which `ixora sa rotate` needs first.
- **The admin.** The admin cannot be locked out. The migrated `admin` assignment stays, the guards refuse to demote, disable or remove the last active admin, and `python -m auth invite <name> --role admin` in the API container still recovers access.
- **ixora-v1 CLI builds before this release** (`1.0.0-dev.1`). `sa create` gets `403 service_account_mint_moved`, and `users role` reads a field that is gone. Install the new `ixora-v1` build with the deploy.

## Checks after the redeploy

1. **Roles and users.** `ixora roles list` shows `admin (locked)` and `member` (default). `ixora users list` shows the same roles as before.
2. **Audit.** `ixora audit` shows the migration's `user.assigned` rows and the boot's `role.set_scopes` rows. `ixora audit decisions --since 10m` shows this session's requests with `jti` token references. Both answer `403` for a member.
3. **MCP card.** `curl <api>/mcp/server-card` shows `title: "ixora"` and `remotes[0].url` as `https://<public host>/mcp`. An `http://` URL means uvicorn does not trust the proxy's address: set `FORWARDED_ALLOW_IPS`. A `/mcp` request with a foreign `Host` and no token answers `401`.
4. **MCP client.** `ixora mcp add claude-code --role <a non-admin role>` prints a configuration. With it, `tools/list` returns 12 tools and the instructions.
5. **Logs.** The API logs show no `authorization_config` deprecation line and no per-decision `agno.authz.engine` lines. On the first boot only, they show one `ixora schema: moved ixora.principals.role …` line and one `Role <name>: applied template version 1, added …` line each for `admin` and `member`.
6. **Latency.** The decision row adds about 1 ms to a request, and a non-admin request makes one role read. Compare with the pre-upgrade image if latency matters.
