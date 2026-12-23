# Operating access

Procedures for the access work done on a running instance: the first admin, people, roles, machines, MCP clients, connections and the agents that use them, the audit trail, lockout and offboarding. Each procedure names the CLI command, the route it calls and what it changes. For the model behind them (principals, roles, credentials, the request lifecycle), see [authentication.md](authentication.md). The rules behind the connection steps are in [connections.md](connections.md). Auth refusal ids are listed in [auth/README.md → Refusals](../../auth/README.md#refusals); connection, runtime and vault ids in [reference.md → Error ids](reference.md#error-ids).

Every `/auth/users*` route needs an admin: members hold no `users:*` scope. Role writes need an admin signed in as a person (a service account gets `403 people_only`). The audit trail needs the admin role: an admin, or a service account holding the `admin` role. A connection is personal or instance: members and admins add and manage their own personal connections, and admins add and change the instance connections every member can use.

## Get the first admin

### Invite the first admin

1. Invite the first admin inside the API container. The one-time code (`ixc_…`) goes to stdout. The service is `api` in the release compose file and `agentos-api` in the repo's:

   ```bash
   docker compose exec api python -m auth invite admin --role admin
   ```

   `--role` is required and names an existing role (`admin`, `member`, or one an admin created). `--expires-in-hours` takes 1 to 720 and defaults to 72.
2. Redeem the code from your workstation. Register the instance and sign in in one step:

   ```bash
   ixora instances add --id local --agentos-url http://localhost:18000 --invite <code>
   ```

   For an instance the CLI already knows, run `ixora login -i local --invite <code>`.
3. Set a password when prompted: 12 to 1024 characters. The CLI stores the returned sign-in key as `SYSTEM_<ID>_AGENTOS_KEY`.
4. Confirm with `ixora -i local whoami`.

[docker-guide.md → Auth](../docker-guide.md#auth) walks the same steps for the repo stack.

### Boot warning: no admin can sign in

In token mode, the boot logs a warning when no enabled admin (other than `local`) has a password, a usable sign-in key, or an unused, unexpired invite or reset code. The warning names the fix: `python -m auth invite <name> --role admin` in the API container.

### Bootstrap key rules

`ensure_bootstrap_admin` (`auth/principals.py`) runs on every boot while `IXORA_ADMIN_TOKEN_SHA256` is set:

- It registers the hash only if no sign-in key has it. A revoked bootstrap key stays revoked across restarts.
- It revokes every other bootstrap key of `admin`.
- If the hash names a `cli` or `browser` key, it logs a warning and changes nothing. This happens after `ixora login` replaced the bootstrap key with a new one while the variable still names it.
- When it registers a new hash and `admin` is not an enabled admin, it raises and the boot stops.

`IXORA_ADMIN_TOKEN_SHA256` must be 64 hex characters. The value is trimmed and lower-cased before it is checked, and an empty value counts as unset. See [config.md → Authentication](../config.md#authentication).

## Sign in and out

| Command | Route | Effect |
|---|---|---|
| `ixora login [--invite <code>] [--user <name>] [--password-stdin] [--label <label>]` | `POST /auth/login` (`client: cli`) | Signs in with a password or a one-time code and stores a `cli` sign-in key (90 days) as `SYSTEM_<ID>_AGENTOS_KEY`. `--label` defaults to the hostname. |
| `ixora logout` | `POST /auth/logout` | Revokes the sign-in key, drops its cached JWT and removes `SYSTEM_<ID>_AGENTOS_KEY` from `.env` (unless the key came from `--key`). |
| `ixora whoami` | `GET /auth/me` | Shows user, kind, role, scopes and the credential in use. |
| `ixora ui [--ui-url <url>]` | `POST /auth/login-links` | Opens the web UI with a single-use login code valid for 60 seconds. |

- `ixora login` needs a configured instance (`-i <id>`) and refuses `--url`. With `--invite`, it prompts for a new password when the code is an invite or reset code.
- `ixora logout` refuses a service-account token (`agno_pat_…`). Revoke one with `ixora sa revoke <name>`.
- `ixora ui` opens `http://localhost:13000` for a local instance (a `localhost` or `127.0.0.1` URL), the release compose file's UI. For a remote instance, the repo's compose stack (`http://localhost:3000`), or a changed `IXORA_UI_PORT`, pass `--ui-url`.
- Repeated failures get `429 rate_limited`: see [authentication.md → Rate limiting](authentication.md#rate-limiting).

Where the CLI keeps credentials:

- The credential for a command is `--key <key>` when given, else the instance's `SYSTEM_<ID>_AGENTOS_KEY` in `~/.ixora/.env`. `<ID>` is the instance id upper-cased, with `-` replaced by `_`. The value may be a secret reference such as `ref+keyring://…`.
- A sign-in key (`ixp_…`) is never sent to an AgentOS route. The CLI exchanges it at `POST /auth/token` for a 15-minute JWT, cached per key under `~/.ixora/cache/jwt/` (mode 0600) and reused until 60 seconds before expiry.
- A service-account token (`agno_pat_…`) is sent as the bearer as is.
- When stderr is a terminal and the output format is table, runtime commands print `<instance> · <user> · <role>` on stderr as they exit, failed commands included (`whoami`, `login` and `logout` do not). Set `IXORA_NO_IDENTITY` to suppress it.

The per-command reference is `docs/runtime/access.md` in the ixora-cli repo.

## Add a person

1. Invite them:

   ```bash
   ixora users invite devuser --role member
   ```

   This calls `POST /auth/users` and prints a one-time invite code on stdout. `--role` takes any existing role and defaults to the default role (`member` until an admin changes it with `ixora roles edit <role> --default`). `--expires-in-hours` takes 1 to 720 and defaults to 72. A taken name is refused with `409 user_exists`.
2. Send the code and the API URL over a private channel.
3. The person redeems it and sets a password (12 to 1024 characters):

   ```bash
   ixora instances add --id acmedev --agentos-url https://acmedev.example.com --invite <code>
   ```

   Or `ixora login -i acmedev --invite <code>` if the instance is already registered, or "Have an invite code?" on the UI sign-in page.
4. They add their own connections: [Add a connection and use it in an agent](#add-a-connection-and-use-it-in-an-agent).

A new invite or reset code for a user voids their earlier unused ones.

## Add a connection and use it in an agent

A connection is a stored sign-on to one database. An agent runs each of its sources on the connection its manifest names, or on the one the apply maps to the source, for every caller and every schedule. Each person adds personal connections; an admin also adds instance connections (`--scope instance`), which every member can read, check, explore and name in a manifest.

1. For an IBM i, get the Mapepire daemon's certificate fingerprint (`sha256:…`) from the IBM i administrator.
2. Add the connection. For an IBM i, the CLI probes the daemon, prints its certificate, asks you to trust it, and prompts for the password:

   ```bash
   ixora connections add acmedev --type ibmi --host db.example.com --user DEVUSER
   ```

   Compare the printed fingerprint with the one from step 1. Unattended, pass the expected fingerprint and the password on stdin; the add fails if the fingerprint differs:

   ```bash
   printf '%s' "$IBMI_PASSWORD" | ixora connections add acmedev --type ibmi --host db.example.com --user DEVUSER \
     --trust sha256:<fingerprint> --password-stdin
   ```

   Another type takes its fields as flags, or a whole source document with `-f <file>`:

   ```bash
   ixora connections add shop --type postgres --host db.example.com --port 5432 --database shop --user agent_ro
   ```

   The server signs on before it stores anything.
3. Confirm the sign-on at any time. For an IBM i, `check` also refreshes the stored profile details:

   ```bash
   ixora connections check acmedev
   ```

4. Use the connection in an agent. Either the manifest's source names it (`sources: {system: {type: ibmi, connection: acmedev}}`), or the apply maps the source to it (here from a clone of [ixora-ai/ibmi-examples](https://github.com/ixora-ai/ibmi-examples)):

   ```bash
   ixora agents apply ibmi-agents/ibmi-agent --connection system=acmedev
   ```

   A name resolves to your personal connection of that name, else the instance one. An apply that puts your personal connection on an agent lends it: everyone who runs the agent, and every schedule, runs on it. The CLI asks you to confirm each lend, and `--yes` confirms without a prompt; the server refuses an unconfirmed lend with `409 lend_confirmation_required`.
5. Read the authority findings the apply prints for an `ibmi` source that declares `requires`. A `missing` finding carries the command that grants the authority (`GRTOBJAUT`, `CHGUSRPRF`, `CHGFCNUSG` or `GRANT`). The apply succeeds either way.
6. Check the result with `ixora agents sources <agent>`: it shows each source, its connection, its scope and access, and its state.

When the IBM i certificate is renewed, `check` reports `certificate_mismatch`. Trust the new one with `ixora connections update acmedev --trust-new-certificate`. When the password changes on the database, store it with `ixora connections update acmedev --password-stdin`.

To remove a connection:

1. Run `ixora connections remove acmedev`. It is refused with `409 connection_in_use` while an agent's source uses it; the response lists the agents.
2. Apply each listed agent again with another connection (`--connection <source>=<name>`), or delete it. Only the agent's owner or an admin can do this.
3. Run the remove again. It deletes the connection and its sealed secrets.

## Change a role

```bash
ixora users role devuser admin
ixora users role devuser member
```

This calls `PATCH /auth/users/{name}`, which takes any existing role and writes it to agno's role store.

- The response names the user's service accounts that were re-scoped to the new role. A role change revokes none: an account's scopes narrow to what the new role grants, and widen again when the role does.
- The user's next request with an access JWT issued under the old role gets `401 session_stale`. The CLI exchanges its sign-in key for a new JWT and retries once.
- The last active admin cannot be demoted (`409 last_admin`). Promote another user first.

## Manage roles

A role is a named list of allow-only scopes, held in agno's role store. Each person and each service account holds one. Only an admin signed in as a person writes roles; a service account gets `403 people_only`, an admin-role one included. An edit applies to every holder on their next request.

```bash
ixora roles list                                # roles, holders and which ones you can grant
ixora roles show ops
ixora roles scopes --role ops                   # the scope matrix, marked for one role
ixora roles create ops --scope agents:read --scope agents:run --description 'Runs agents'
ixora roles edit ops --add sessions:read --remove agents:run
ixora roles edit member --default               # the role an invite gets without --role
ixora roles delete ops
ixora roles reset member
```

These call `GET /auth/roles`, `POST /auth/roles`, `PATCH /auth/roles/{name}`, `DELETE /auth/roles/{name}` and `POST /auth/roles/{name}:reset`.

- A scope is `<resource>:<action>` (a cell of `ixora roles scopes`) or `<agents|teams|workflows>:<id>:<action>` for one agent, team or workflow. A role needs at least one.
- `agent_os:admin`, `users:write`, `users:delete`, `config:write`, `vault:write` and `vault:delete` cannot be put in a role (`400 scope_reserved`). Only the `admin` role holds them, through `agent_os:admin`.
- Two roles are shipped. `admin` is locked (`409 role_locked`). `member` is editable and is the default for invites.
- A scopes edit re-scopes the service accounts that hold the role or whose owner holds it, narrower or wider, and the response names them. `roles edit` asks before it adds a privileged scope (write, delete or `service_accounts`) to a role that service accounts hold; `--yes` skips the prompt.
- A role cannot be deleted while it is the default (`409 role_default`) or while a person or an unrevoked service account holds it (`409 role_in_use`, which lists them; an expired account still holds its role). Move the holders first: `ixora users role <user> <role>`, `ixora sa role <account> <role>`, or revoke an account with `ixora sa revoke <account>`. An expired account can only be revoked.
- `roles reset member` restores the shipped scopes and re-creates a deleted `member`. `roles reset admin` repairs the admin role. A release that adds scopes to a shipped role adds only those scopes at the next start; a scope an admin removed stays removed.
- Every role and assignment change is on the change trail with its actor: [Read the audit trail](#read-the-audit-trail).

## Reset a password or reissue an invite

```bash
ixora users reset devuser [--expires-in-hours N]
```

This calls `POST /auth/users/{name}:reset`.

- A user who never signed in gets a new invite code (72 hours by default).
- Any other user gets a reset code (24 hours by default).
- The user redeems either with `ixora login --invite <code>` and sets a new password. Redeeming a reset code revokes all of the user's sign-in keys and service accounts.
- A disabled user is refused with `409 user_disabled`. Run `ixora users enable devuser` first.

## Service accounts for CI and products

A service account is a machine identity with its own token. It holds one role. A person mints it with a role their own role covers.

1. Pick a role. List the roles you can give an account (`GRANTABLE`):

   ```bash
   ixora roles list
   ```

   This reads `GET /auth/roles`. For one agent only, an admin creates a role once:

   ```bash
   ixora roles create orders-portal --scope agents:read --scope agents:order-status:run
   ```

   This calls `POST /auth/roles`. Per-resource scopes take the form `agents:<id>:run`.
2. Create the account:

   ```bash
   ixora sa create ci-runner --role orders-portal
   ```

   This calls `POST /auth/service-accounts`. The token lasts 90 days by default. Set `--expires-in-days` (1 to 3650; a member's at most 90) or `--never-expires` (admins only). A role with write, delete, `service_accounts` or `agent_os:admin` scopes is privileged and needs `--allow-privileged`.
3. Store the `agno_pat_…` token in the CI secret store. It is shown once. Pass it with `ixora --key <token> …` or as `Authorization: Bearer <token>` on HTTP calls.
4. Replace the token with `ixora sa rotate ci-runner`. Retire the account with `ixora sa revoke ci-runner`. Give it another role with `ixora sa role ci-runner <role>`.

Rules:

- Only people mint and set roles. A service account or a scheduled run gets `403 people_only`. agno's own `POST /service-accounts` is refused (`403 service_account_mint_moved`).
- The role must exist, and your role must hold every scope of it: otherwise it is `404 role_not_found`, as for a role `ixora roles list` does not show you. An admin setting the role of another person's account gets `403 role_exceeds_owner` with the scopes that person's role lacks.
- The account stores the scopes both its role and its owner's role grant. When an admin edits the role, or changes the owner's role, the account's scopes follow at once, narrower or wider: the response lists the re-scoped accounts. Nothing is revoked; an owner demoted below the account's role leaves it clamped (`ixora sa list` shows `(clamped)`), and promoting the owner back restores it.
- A name stays with its first owner, including after revocation. Another owner gets `409 service_account_name_taken`; your own active account of that name gives `409 service_account_exists`.
- On every request, the owner must be enabled (`401 service_account_owner_disabled`) and hold a role (`403 no_role`), and the owner's role and the account's role must still grant every scope the account stores (`401 service_account_exceeds_role`).
- An account minted before roles shows no role. It keeps its scopes until its owner's role no longer grants one of them; then it is refused until you bind it: `ixora sa role <name> <role>`. `ixora sa rotate` needs that first.
- The account runs as `sa:<name>`, with its own sessions, memories and traces. Its runs use the connections the agent's sources name, as anyone's do, and it cannot name another connection for a run.
- The account reads and runs the published agents, teams and workflows its role allows, its owner's included. It changes only the components it created. Its owner's drafts stay the owner's.
- Schedules it owns stop firing when the account or its owner is inactive (`401 schedule_owner_inactive`), or when the account no longer holds the route's scopes (`403 schedule_owner_denied`).
- `ixora sa rotate` works for the owner only. It revokes the account, then mints one with the same name, role and lifetime. If the mint fails, the CLI prints the `ixora sa create` command that recreates it.
- A revocation takes effect on the next request (`401 invalid_token`). The one exception, `ixora sa rotate` with several API replicas, is in [security-model.md → Known limits](security-model.md#known-limits).

## Connect an MCP client

Every instance serves MCP over streamable HTTP at `<api-url>/mcp`, with nine tools: `get_agentos_config`, `run_agent`, `run_team`, `run_workflow`, `get_run`, `continue_run`, `cancel_run`, `get_sessions` and `get_session_runs`. The server is named `ixora` and sends instructions to the client. A client authenticates with a service-account token, so it holds a role.

`run_agent` and `run_team` run in the background unless the client passes `background=false`. The call returns the result when the run ends within 20 seconds. Otherwise it returns status `RUNNING` with a `run_id`, and `get_run` waits for the result. A run goes on when the client times out or disconnects, and its tool calls still run on the connections of the agents' sources. The client stops a run with `cancel_run`. Starting the work again after a timeout runs it twice.

1. An admin creates a narrow role once. `member` holds far more than a client needs.

   ```bash
   ixora roles create mcp-client \
     --scope config:read --scope agents:read --scope agents:run \
     --scope teams:read --scope teams:run \
     --scope workflows:read --scope workflows:run --scope sessions:read
   ```

   `get_agentos_config` lists only the agents, teams and workflows the role can read, so each kind the client runs needs its `:read` scope as well as `:run`.

2. Anyone whose role holds those scopes connects a client:

   ```bash
   ixora mcp add claude-code --role mcp-client
   ```

   `<client>` is `claude-code`, `bob`, `langflow` or `generic`.

- `mcp add` mints a service account (`mcp-<client>-<you>` unless `--name` is given) through `POST /auth/service-accounts` and prints the client's configuration on stdout, with the token inline. The token is shown once. Lifetime is as for any account: 90 days by default.
- A role that holds `agent_os:admin` is refused: the configuration would hold a standing admin credential.
- Each tool needs the scope of the REST route it stands for (`agents:run` for `run_agent`, and so on), within the account's role. Database tools run on the connections the agent's sources name.
- To give clients an agent as a tool of its own, publish it: `ixora mcp tools add --agent <id>`. A client sees the tool when its role can run the agent. `get_run`, which returns a run longer than 20 seconds, also needs the `:read` scope. `ixora mcp tools builtin off` leaves clients with the published tools only.
- Rotate or revoke the account like any other: `ixora sa rotate <name>`, `ixora sa revoke <name>`.
- `GET <api-url>/mcp/server-card` is public. Its `title` is the server name, and its `remotes[0].url` should be the public `https` URL. Behind a proxy, uvicorn must trust the proxy's `X-Forwarded-Proto` (`FORWARDED_ALLOW_IPS`) or the card shows `http`.
- A tool call shows in the decision trail as a `POST /mcp` row and a row for the REST route the tool stands for.

Per-command reference: `docs/runtime/mcp.md` in the ixora-cli repo.

## Sign in from os.agno.com

Ixora works without os.agno.com. To let people use the instance from the os.agno.com control plane as their own Ixora users, rather than through a shared service account, connect it once and give each person's Ixora user their os.agno.com email. Nothing restarts.

1. In os.agno.com, turn on token-based authorization (JWT) for the OS and save the public key it shows to a file. Do not set it as `JWT_VERIFICATION_KEY`, even though os.agno.com says to: in token mode the boot refuses that setting.
2. Connect, with the AgentOS id from the OS settings:

   ```bash
   ixora control-plane connect --os-id <AgentOS id> --public-key-file os.pem
   ```

3. Give each person's user the email they sign in to os.agno.com with:

   ```bash
   ixora users invite william.smith@ibm.com            # a new user, named william.smith
   ixora users edit devuser --email dev.user@ibm.com   # an existing user
   ixora users edit admin --email me@ibm.com --allow-control-plane
   ```

From then on the person's os.agno.com sessions, runs and approvals belong to their Ixora user, the same one the CLI signs in as. Their Ixora role decides what they can do; os.agno.com org roles do not. An admin needs `--allow-control-plane`, because whoever controls their os.agno.com account controls the instance ([security model](security-model.md)). Inviting someone to the os.agno.com org gives them no access until their Ixora user has their email, unless the instance was connected with `--join auto`.

`ixora users list -o wide` shows each email and the last os.agno.com sign-in. `ixora users edit <name> --no-email` ends one person's access; `ixora control-plane disconnect` ends everyone's and keeps the emails. If os.agno.com makes a new key for the OS, run `connect` again with it.

Service accounts remain for MCP servers and other programs. A service account pasted into os.agno.com earlier can be revoked with `ixora sa revoke <name>` once people sign in this way.

## Disable and enable

```bash
ixora users disable devuser
```

This calls `POST /auth/users/{name}:disable`. The CLI shows the plan and asks for confirmation; `--yes` skips the prompt, and without a terminal `--yes` is required. Disabling:

- signs the user out everywhere: all their sign-in keys are revoked;
- voids their unused codes;
- revokes their service accounts and evicts the tokens from the verifier cache;
- keeps their connections and sealed passwords;
- makes every agent source on their personal or agent-owned connections refuse with `connection_owner_disabled`, at the run guard and at the next tool call;
- makes schedules owned by them or their service accounts refuse when they fire.

The response gives the number of revoked sign-in keys and lists the revoked accounts, the user's connections, and the schedule owners (the user and each `sa:<name>` that owns a schedule).

Apply the agents that use those connections again, with another connection for each affected source. Only the agent's owner or an admin applies (`403 not_agent_owner`):

```bash
ixora agents apply <dir> --connection <source>=<connection>
```

Disable is idempotent. The last active admin cannot be disabled (`409 last_admin`).

```bash
ixora users enable devuser
```

This calls `POST /auth/users/{name}:enable`. It clears the disabled state and the old password, and restores no credential. Follow it with `ixora users reset devuser` and send the new code.

## Remove a user

Removal deletes the user and everything stored for them, in one transaction, for good.

1. Preview:

   ```bash
   ixora users remove devuser
   ```

   The CLI calls `DELETE /auth/users/{name}?dry_run=true`. A dry run runs the same statements and rolls back, so its counts match a real removal.
2. Confirm. The CLI then calls `DELETE /auth/users/{name}`. `--yes` skips the preview and prompt; without a terminal, `--yes` is required.

What is deleted:

- the sources of their stored agents;
- model overrides of their stored agents;
- their connections;
- their personal toolkits;
- their vault secrets, each with a `vault_audit` row (purpose `user.remove`); the audit trail stays;
- their sign-in keys and one-time codes;
- the agents, teams and workflows they stored, with links and versions; enabled schedules aimed at those are disabled with reason `target_archived:<type>:<id>`;
- the spans of their traces;
- every row keyed by the user's name, or by `sa:<name>` of any service account they ever owned, in each base table outside `pg_catalog`, `information_schema` and `ixora` that has a `text` or `varchar` `user_id` column. This covers sessions, memories, learnings, traces, schedules, service accounts and knowledge rows. The rule applies to whatever tables exist at runtime, not a fixed list.

Other references to the user (who invited, applied or set something) become NULL. The response lists in `sources_forgotten` the other users' agents that had a source on one of the user's connections. Those sources are removed with the user, and a run of such an agent is refused with `409 source_connection_gone` until its owner applies it again with another connection. Instance toolkits the user added are reassigned to you, and their header values are sealed again under you.

Refusals:

| Error | When |
|---|---|
| `404 user_not_found` | No such user |
| `409 cannot_remove_self` | You named yourself |
| `409 last_admin` | The user is the last active admin |
| `409 bootstrap_admin` | The user is `admin` while `IXORA_ADMIN_TOKEN_SHA256` is set. Unset it and restart first. |
| `503 vault_unavailable`, `409 credential_unreadable` | A reassigned instance toolkit's header values could not be sealed again. A dry run seals nothing, so only the real removal returns these |

After the removal commits, the API evicts the removed service-account tokens from the verifier cache, retires the Mapepire pools of the removed connections and clears the skills cache. A failure here is logged, not returned. A run already in flight for the user can still write its session after the removal. A schedule that a request in flight writes after the removal never fires: it is older than the next user or service account given that name.

The name is free for a new invite.

## Read the audit trail

Admins read agno's two audit trails with the CLI:

```bash
ixora audit --limit 20                       # who changed which role or assignment
ixora audit --search devuser                 # changes that name devuser, or that devuser made
ixora audit decisions --since 10m            # every request in the last 10 minutes
ixora audit decisions --search insufficient_scope
ixora audit decisions --search sa:ci         # one service account's requests
```

- `ixora audit` and `ixora audit changes` list the change trail: the actor, the action (`role.set_scopes`, `user.assigned`, `service_account.assigned`, …), the role or person, and the change. The migration and the boot show as actors `migration` and `boot`; `python -m auth` shows as `container-exec`.
- `ixora audit decisions` lists the decision trail: one row for each authenticated request, with the actor, `access.allowed` or `access.denied`, the route (a denial adds its reason, such as `(session_stale)` or `(insufficient_scope)`) and a token reference. A JWT's reference is its `jti`: its first 36 characters are the sign-in key id in `ixora.auth_audit.credential_id`, so a row leads back to the sign-in. An MCP tool call shows as a `POST /mcp` row and a row for the REST route the tool stands for. A schedule or Routine change Ixora Assistant makes from the chat shows as a row for the REST route it stands for, marked `[Ixora Assistant]`.
- Each run makes one request for one page, newest first. `--limit` is the page size (1 to 1000, default 20) and `--page` the page. `--search` is a substring of the actor, action or target. `--since` takes `30m`, `24h`, `7d` or an ISO date or time and drops older rows from the page; the API has no date filter, so when the whole page is newer, stderr names the next `--page`.
- A member, or a service account holding a member role, gets `403`: the trails are admin-only. The routes behind them are `GET /authz/audit` and `GET /authz/decisions`.
- Reading the decision trail writes a row for each read.

The change trail is kept. The decision trail keeps `IXORA_AUDIT_RETENTION_DAYS` days (default 30): the API deletes older rows when it starts and then every 24 hours. Set the variable in the API's environment (the `.env` of a compose stack, `api.env` in the OpenShift chart) and restart. At roughly 200 bytes a row, an MCP client polling once a second adds about 50 MB a day, so lower the retention on a busy instance. The tables are `ai.agno_authz_audit` and `ai.agno_authz_decisions`, in the database a backup already covers. Details: [auth/README.md → Audit trail](../../auth/README.md#audit-trail).

## Recover from lockout

When no admin can sign in, run this in the API container:

```bash
docker compose exec agentos-api python -m auth invite admin --role admin
```

For an existing user it sets the role, clears the disabled state, and prints an invite code (never signed in) or a reset code on stdout. Earlier unused invite and reset codes stop working. Redeem it with `ixora login --invite <code>` or `ixora instances add … --invite <code>`. Container access already implies control of the database and the vault key, so this needs no other credential.

## Rotate the vault key

The procedure is in [vault.md → Rotating the key](vault.md#rotating-the-key).

## Local development without auth

Set `IXORA_AUTH=none` in the repo's `.env` and restart `agentos-api`. Every request then runs as the built-in admin `local`, with no credential. Use it on the repo compose stack only. The release compose file sets `IXORA_AUTH: token`, and `.env` cannot override it.

What stops working, with `409 auth_disabled`:

- `/auth/login`, `/auth/token`, `/auth/logout`, `/auth/login-links`: `ixora login` and `ixora logout`. `ixora ui` opens the UI without a login link.
- `/auth/users*`, `/auth/roles*` and `/auth/service-accounts*`: every `ixora users`, `ixora roles` and `ixora sa` command except `sa revoke`.
- `DELETE /service-accounts*`: `ixora sa revoke` and `rotate`.

The name `local` is reserved and cannot be invited.
