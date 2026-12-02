# Connection management

A connection is a stored IBM i sign-on. Every IBM i tool call and every `ixora explore` request runs on one. This page covers a connection's lifecycle (probe, trust, add, check, update, re-trust, remove), the default connection, how a tool call picks a connection, the run guard, authority checks, Mapepire pools and exploration.

[docs/agent-runtime/README.md](../agent-runtime/README.md) stays the home of the runtime model and its terms (slot, binding, surface, covered, override). The rationale for each rule is in [docs/agent-runtime/DECISIONS.md](../agent-runtime/DECISIONS.md). How the password is encrypted is in [vault.md](vault.md). Every route, refusal and variable is listed in [reference.md](reference.md).

Code: `connections/` (service, routes, sign-on, exploration), `runtime/` (bindings, resolution, run guard, authority checks), `mapepire/` (transport and pools).

## What a connection is

A row in `ixora.connections`, owned by one principal:

- `host`, and `port` (the Mapepire daemon port, default `8076`).
- `user_profile`: the IBM i user profile, stored upper-cased.
- `options`: JDBC options as JSONB. They always include `access`, default `read call`.
- `tls_fingerprint`: the pinned certificate, `sha256:<64 hex>`.
- `password_secret_id`: a reference to the vault secret that holds the password. The password itself is never in the row and never returned by any route.
- `credential_version`: starts at `1` and increases with every update that changes the password, options or pin. It keys the connection's pools.
- Profile columns, refreshed by every sign-on: `system_name`, `release`, `special_authorities`, `group_profile`.
- Timestamps: `created_at`, `updated_at`, `last_checked_at`, `last_used_at`.
- `is_default`: whether this is its owner's default connection.

Constraints:

- `(owner_id, name)` is unique (`connections_owner_name_key`).
- An owner has at most one default. A partial unique index, `connections_owner_default_key` on `owner_id WHERE is_default`, enforces it.

No IBM i credentials come from the environment. There is no `DB2i_HOST`, `DB2i_USER` or `DB2i_PASS` runtime setting. Every IBM i job runs as a stored connection.

## Input rules

Invalid input is refused with 422 `invalid_connection`.

- User profile: stripped, upper-cased, and must match `[A-Z$#@][A-Z0-9$#@_]{0,9}` (up to 10 characters).
- Name: must match `[A-Za-z0-9_$#@][A-Za-z0-9_$#@.-]{0,63}`. It cannot contain `/`, which separates `<owner>/<name>`, and it cannot parse as a UUID.
- Host: not empty, with no whitespace and none of `/ ? # @`.
- Port: 1 to 65535.
- Fingerprint: accepted as `sha256:<hex>`, colon-separated hex, or bare hex, and normalized to lower-case `sha256:` plus 64 hex digits.
- JDBC options: keys are not empty, and neither keys nor values may contain `;` or `=`. `access` is one of `read only`, `read call`, `all`. Unsetting `access` restores `read call`.

## Adding a connection (trust on first use)

1. Run `ixora connections add --host acmedev.example.com --user DEVUSER`. The CLI calls `POST /connections/probe` with the host and port. The server opens a raw TLS connection to the daemon without verifying its certificate (10-second timeout for connect plus handshake), reads the certificate, and closes the transport without sending anything after the handshake. It returns `fingerprint`, `subject`, `issuer`, `not_after` and `self_signed`.
2. Confirm the fingerprint out of band, for example with the IBM i administrator. The CLI prints the certificate and asks. Non-interactive alternatives:
   - `--trust sha256:<fp>` accepts the certificate only if its fingerprint matches.
   - `--yes` accepts whatever the probe saw.

   When the CLI cannot prompt (no terminal, or the password comes from `--password-stdin`) and neither flag is given, it stops and stores nothing.
3. The CLI posts `POST /connections` with `host`, `port`, `user`, `fingerprint`, optional `name` and `options`, and the password. The password comes from a prompt or from `--password-stdin`.
4. The server gets the vault first, so an unavailable vault refuses the request (503 `vault_unavailable`) before any sign-on. It then signs on through the pin with the merged JDBC options and runs one SQL statement that reads:
   - the system name, from `QSYS2.SYSTEM_STATUS_INFO_BASIC.HOST_NAME` (the `CHGNETA` name, not `CURRENT SERVER`);
   - `CURRENT USER`;
   - the release, from `SYSIBMADM.ENV_SYS_INFO`;
   - the group profile, from `QSYS2.USER_INFO_BASIC` (`*NONE` or empty is stored as null);
   - the eight special authorities `*ALLOBJ`, `*SECADM`, `*JOBCTL`, `*SPLCTL`, `*SAVSYS`, `*SERVICE`, `*AUDIT`, `*IOSYSCFG`, through `QSYS2.SQL_CHECK_SPECIAL_AUTHORITY`.
5. In one transaction the server locks the owner's principal row, seals the password in the vault (kind `connection.password`, named by the connection id, bound to host, port, user and fingerprint), and inserts the row.

Naming and defaults:

- The default name is `<user>@<system>` in lower case, using the system name the IBM i reports, for example `devuser@acmedev`. A name the owner already uses is 409 `connection_name_taken`.
- The first connection an owner adds while they have no default becomes their default.
- `access=all` in `--option` prints a CLI warning: that connection's SQL runs without the read-only statement gate, limited only by the profile's authority. `run_tool` keeps the gate: it runs only one SELECT, WITH or VALUES statement on every connection.

Sign-on failures:

- A certificate that does not match the pin is 400 `certificate_mismatch`, with `expected` and `actual` in the body. `actual` is what the probe returns for that host and port.
- Every other failure is 400 `signon_failed` with one of three fixed messages: the credentials were rejected (wrong or expired password, unknown or disabled profile; which one is not said), the sign-on query failed, or the host could not be signed on at (unreachable, not TLS on that port, not a Mapepire daemon, or a sign-on that took longer than 30 seconds). The daemon's own text goes to the server log only.

Probe failures return 400 `signon_failed` with one generic message: the host is unreachable or does not speak TLS on that port. The probe does not say why, because any principal holding `connections:write` may probe any host, and the answer must not map the API's network. Add, check and update take any host too, so their failures say no more than the probe does.

Sign-on limits. The IBM i counts every rejected sign-on as a profile toward its `QMAXSIGN` (3 as shipped; `QMAXSGNACN` then disables the profile), from every client, and only a valid sign-on resets the count. Add, check and update sign on as any profile a caller names. So the server answers 429 `rate_limited`, without signing on:

- once 2 sign-ons in a row as that profile on that system were rejected, whoever asks. Sign-ons in progress count as rejected. The hold ends when a sign-on as that profile succeeds through Ixora (add, check, update, or a pool opening a job for an agent or for explore), or 24 hours after the last rejection.
- while another of the caller's sign-ons is in progress.
- once the IBM i rejected 5 of the caller's sign-ons within 15 minutes.

The system is the certificate the daemon presents, whatever host name is given. The server reads it before it counts a sign-on, so a host that does not present the pin holds no one else's sign-on. Every hold gives the same message, which says nothing about other people's sign-ons.

A pool's rejected sign-ons (a stored password the IBM i no longer takes) do not count, so the owner can still store the new password with `update`.

A mistyped password costs one rejection on the IBM i and holds nothing. Two in a row hold add, check and update as that profile on that system for everyone, for up to 24 hours. Agents keep running on stored connections.

What remains:

- The IBM i's count does not expire. A profile that nobody signs on as can still be disabled after about a day on the defaults: two rejections, the 24-hour hold, then a third.
- Sign-ons from outside Ixora (5250, ACS) and a pool's rejected sign-ons count on the IBM i too.
- A rejection is recognised by an HTTP 401 or 403, or by JT400's English text "rejected the connection". mapepire-server sends no SQLSTATE for a rejected sign-on, so on a daemon whose Toolbox messages are translated, rejections are not counted and nothing is held.
- With one rejection on record, a member who runs a TCP relay to the real daemon can pass the certificate check and then stall the sign-on. That holds the pair for everyone until the sign-on times out, and the member can repeat it. A DNS name that answers the daemon's address for the certificate read and another for the sign-on does not: both use one lookup.
- The holds are in memory, so a restart of the API clears every hold.

## Checking

`ixora connections check <name>` calls `POST /connections/{ref}/check`. The server decrypts the stored password, signs on again through the stored pin and options, and refreshes `system_name`, `release`, `special_authorities`, `group_profile` and `last_checked_at`. It keeps `updated_at` and does not bump `credential_version`. The CLI exits 1 when the check fails.

A password changed on the IBM i outside ixora is not detected until a sign-on fails: pooled jobs that are already open keep working, and new jobs fail. After that rejected sign-on, tool calls on the connection fail at once for 5 minutes (see [Pools and transport](#pools-and-transport)) unless the password is updated. Store the new password with `ixora connections update <name> --password-stdin`, or run `update` with no flags in a terminal to be prompted. After two `check`s in a row that the IBM i rejected, `update` is held too (see [Sign-on limits](#adding-a-connection-trust-on-first-use)), until 24 hours have passed or the API restarts; rejections in agents' tool calls do not hold it.

## Updating and changing certificate trust

`PATCH /connections/{ref}` accepts `password`, `options`, `unset_options` and `fingerprint`. `ixora connections update <name>` maps `--password-stdin`, `--option key=value`, `--unset-option key` and `--trust-new-certificate` onto it.

When no password is given and the merged options and the pin equal the stored ones, the server returns the row without signing on. Otherwise:

1. It decrypts the current password, even when a new one is given. A row edited outside ixora fails here with 409 `credential_unreadable`, before a new password is sent to wherever the row now points.
2. It signs on with the new password (or the current one), the new options and the new pin. A failure stores nothing.
3. On a new password or a new pin, it re-seals the password under the same secret id with the new bound fields.
4. It stores the options and pin, refreshes the profile columns, and increments `credential_version`.
5. It retires the old version: drops the cached target and closes that version's agent and explore pools.

Re-trust after a certificate renewal:

```bash
ixora connections update devuser@acmedev --trust-new-certificate                    # prompt
ixora connections update devuser@acmedev --trust-new-certificate --trust sha256:<fp>
ixora connections update devuser@acmedev --trust-new-certificate --yes
```

The CLI probes the connection's current host and port, shows the certificate, and sends the confirmed fingerprint in the PATCH. `--trust` and `--yes` apply only with `--trust-new-certificate`. When `check` or `update` reports `certificate_mismatch`, the CLI prints this command.

Setting `access=all` prints the same CLI warning as on add. On agent tool calls, `access=all` skips the lexical statement gate for the tools that ask for confirmation (`validate_and_run_sql`, `run_write_tool`); `run_tool` still runs only queries. Exploration still caps it at `read call`.

## Removing

`ixora connections remove <name>` calls `DELETE /connections/{ref}`:

1. The server refuses with 409 `connection_in_use` while any binding on the connection is in force. The body lists the agents in `agents`.
2. In one transaction it deletes the bindings that run nothing (the agent is gone, no longer declares the slot, or its surface changed since the bind), then the connection row, then its vault secret.
3. It retires the connection's pools.

`agent_bindings.connection_id` is a `RESTRICT` foreign key, so a bind that lands after the in-use check turns the delete into `connection_in_use`.

Removing the owner's default leaves the owner without one. No other connection is promoted.

## References and visibility

A `ref` in a route or CLI command resolves as follows:

- A bare name resolves only among the caller's own connections.
- An id or `<owner>/<name>` reaches another owner's connection only for admins. For members it still resolves only among their own.
- `GET /connections` lists the caller's own. `GET /connections?all=true` (`ixora connections list --all`) lists everyone's and is admin-only: 403 `admin_required`.

`GET /connections` and `GET /connections/{ref}` add `bound_agents`, the agents whose slots the connection fills under a binding in force.

## The default connection

`ixora connections default [name | --clear]` reads, sets or clears the caller's default:

- `GET /connections:default` returns it, or 404 `no_default_connection` with the hint `ixora connections default <name>`.
- `PUT /connections:default {"connection": <ref>}` sets it. The connection must be the caller's own: an admin who names another owner's connection gets 403 `connection_not_owned`. Setting it does not change `updated_at`.
- `DELETE /connections:default` clears it. Clearing is idempotent.

A default is never shared. It runs the caller's own runs only, as described in [How a tool call picks a connection](#how-a-tool-call-picks-a-connection), and never scheduled runs.

## Profile slots and bindings

A tool's slot comes from the agent object's own `dependencies`, never from the run form:

1. `ibmi_tool_profiles[tool]` for a YAML tool.
2. Else `ibmi_default_profile`.
3. Else `default`.

If the agent declares `ibmi_profiles` and none of them is the tool's, the tool has no slot and returns `PREFLIGHT_TOOL_NOT_IN_SCOPE`.

The slots an agent declares:

- A stored agent: the entries of its config's `dependencies.ibmi_profiles` (`name`, `description`, `requires`). A stored agent that declares none but carries the IBM i toolkit has the implicit slot `default`.
- A code-defined agent or team carrying `IBMiToolkit`: one slot, `default`.
- Anything else has no slots, and binding it is 400 `not_an_ibmi_agent`.

`ixora agents bind <agent> [slot=]<connection>... [--allow-override]` calls `PUT /agents/{id}/bindings {bindings, allow_override}`. A single-slot agent takes the connection without a slot name (key `""`).

- Only the agent's owner or an admin may bind: 403 `not_agent_owner`. Code-defined agents are admin-only.
- Each connection must be the caller's own: an admin who names another owner's connection gets 403 `connection_not_owned`.
- A slot already bound to another principal's connection is 409 `profile_bound` (with `owner`) unless the caller is an admin.
- A slot the agent does not declare is 400 `unknown_slot`.
- Binding also deletes rows for slots the agent no longer declares.
- Each row records `connection_id`, `surface`, `allow_override`, `bound_by` and `bound_at`. The binding names the connection by id, so renaming the connection keeps it.

The binding records the stored agent's definition surface: a SHA-256 over its tool names, its `ibmi_*` dependencies other than `ibmi_profiles`, and its toolkits. When the declared profiles leave tools without a slot (several profiles, no default profile), the surface also records that, because dropping the declarations would move those tools onto the `default` slot's binding. When the surface changes, the binding no longer covers the agent and the slot reads as unbound until the connection's owner binds it again. An apply or rollback by the connection's owner extends the binding to the new surface. Code components record no surface.

`allow_override` lets a person with a default connection run the slot on that default instead. Binding again without it turns override off for the slots in that request. It is refused with 400 `override_personal_toolkit` while the agent's current config uses a personal toolkit, because a caller's IBM i data would reach a host only the toolkit's owner approved.

`GET /agents/{id}/bindings` shows each slot, its bound connection, `allow_override`, and `effective`: what the slot runs on for the caller, and `via`.

## How a tool call picks a connection

`runtime.resolve.resolve_target` decides, for the slot from the previous section:

1. **Binding.** A binding that covers the loaded agent runs the slot (`via=binding`). When the binding allows override, the caller is a person (not `sa:<name>`, not a scheduled run) with a default connection, and the running config uses no personal toolkit, the caller's default runs it instead (`via=default`).
2. **Caller's default.** Without a covering binding, the caller's default runs the slot (`via=default`) only when the agent is covered for the caller: code-defined, or its running version was applied by the caller. `applied_by` stores the principal's name, and a service account's principal is its owner, so a service account's runs use its owner's default for agents the owner applied.
3. **Refused.** Otherwise the call returns `RUNTIME_PROFILE_UNBOUND`, naming `ixora agents bind ...` and, when the caller's default would cover the agent, `ixora connections default <name>`.

Other outcomes:

- A binding is stale, and its override lapses with it, when its surface differs from the loaded agent's, or when a stored agent object carries no surface stamp. The slot then follows steps 2 and 3.
- A code agent id that also names a stored component raises `ShadowedAgent` (reported as `RUNTIME_PROFILE_UNBOUND`) until the stored component is archived.
- A binding on a connection whose owner is disabled refuses the call with `RUNTIME_PROFILE_UNBOUND`, naming `connection_owner_disabled` and the rebind command.
- A connection whose password cannot be revealed (it no longer decrypts, or the vault is unavailable) returns `RUNTIME_CONNECTION_UNAVAILABLE`.

Who the caller is:

- The request's principal, when the run's `user_id` is the principal's name or `sa:<name>`. Under `IXORA_AUTH=none` it is always `local`, except for a scheduled run.
- Nobody for a scheduled run. With authentication on, also nobody for a WebSocket run or a run whose `user_id` names someone other than the request's principal. These runs use bindings only.

Each result envelope carries `meta.ran_as` (`USER@SYSTEM`, or the host when the system name is unknown), `meta.connection` (the connection name) and `meta.via` (`binding` or `default`). A resolved call updates `connections.last_used_at` at most once every 300 seconds per connection.

For the full walk-through, including the statement gate and the vault audit row, see [docs/agent-runtime/README.md#one-tool-call](../agent-runtime/README.md#one-tool-call).

## Run guard

`RunGuardMiddleware` (`runtime/guard.py`) refuses runs that cannot run before agno loads the component:

- `POST /agents/{id}/runs` is refused with 409 `profile_unbound` when some slot runs on nothing for the caller. The body carries `unbound` and `bind_command`. A run that pins a version (form field `version`) passes, and its tool calls decide.
- A run from the scheduler loopback (`POST /agents|teams|workflows/{id}/runs`) is refused with 409 `bindings_required` when any slot lacks a binding in force. For a code-defined team or workflow this covers every IBM i agent it runs, reported as `<agent>/<slot>`.
- `POST /schedules`, and `PATCH /schedules/{id}` that sets `endpoint` or `method`, are refused with 409 `bindings_required` on the same rule. The endpoint is percent-decoded first. The agent and the stored schedule are read as the caller may see them, so another caller's draft or schedule passes, and agno answers. A stored team or workflow names its members only when it runs, so its unbound slots are refused at fire time by each tool call.

`GET /agents/{id}/runtime` reports `runnable` (every slot runs on something for the caller), `schedulable` (every slot has a binding), `unbound`, `bind_command`, `can_bind` and `override_ignored`.

## Authority checks

After a bind, the server checks each assigned slot's declared `requires` as the bound connection's user profile. Checks are warn-only: each requirement becomes a finding with status `ok`, `missing` (with a fix line) or `unknown`. The bind succeeds regardless.

| Requirement | How it is checked | Fix line when missing |
|---|---|---|
| `objects` | `CHKOBJ OBJ(lib/obj) OBJTYPE(type) AUT(authority)` through `SELECT QSYS2.QCMDEXC(?)`. Default authority `*USE`. A `*LIB` is checked as `QSYS/<lib>`. A `*FILE` given by its SQL name is checked under its system name from `QSYS2.SYSTABLES`. | `GRTOBJAUT` |
| `special_authorities` | `QSYS2.SQL_CHECK_SPECIAL_AUTHORITY` | `CHGUSRPRF ... SPCAUT(...)` |
| `function_usage` | `QSYS2.SQL_CHECK_FUNCTION_USAGE` | `CHGFCNUSG ... USAGE(*ALLOWED)` |
| `sql_privileges` | `EXECUTE` on a `PROCEDURE` or `FUNCTION` checks `*OBJOPR *EXECUTE` on the program in `QSYS2.SYSROUTINES.EXTERNAL_NAME`. Other privileges are `unknown`. | `GRANT EXECUTE ON ...` |

A check that fails to run for any reason (an older release, a refused job) is `unknown`, never an error.

When the bound profile has `*ALLOBJ`, the response adds a note: every object check passes for it, so the findings prove nothing about least privilege. Check under a profile without `*ALLOBJ`.

## Pools and transport

Jobs are pooled in the API process:

- Agent pool key `conn:<id>:v<credential_version>`; exploration uses the same key with `:explore` appended. A new `credential_version` opens fresh pools, and the old version's pools are closed.
- Limits come from `MAPEPIRE_POOL_MAX_SIZE`, `MAPEPIRE_POOL_MIN_IDLE`, `MAPEPIRE_POOL_IDLE_TIMEOUT_SECONDS`, `MAPEPIRE_MAX_POOLS` and `MCP_TOOL_TIMEOUT_SECONDS` (defaults in [reference.md → Environment variables](reference.md#environment-variables)).
- Past `MAPEPIRE_MAX_POOLS`, the least-recently-used pool with no job in use is evicted; a busy pool never is.
- Jobs are handed out LIFO. A job idle longer than 60 seconds is pinged before reuse and replaced if the ping fails. With no job idle, a call starts opening one and takes whichever is free first: that job or one another call releases.
- A job is discarded after any error other than a server-reported SQL error (timeout, transport failure, cancellation), because it may still be running the statement. It is closed in the background.
- A job that read a reply larger than 1 MiB is closed instead of kept idle: the WebSocket library keeps that reply's buffer while the socket is open. The next call opens a new job.
- Every sign-on the IBM i rejects counts toward the profile's `QMAXSIGN`. Until a pool's first sign-on succeeds, it signs on one job at a time, and calls queued behind a failed sign-on share its error. After a rejected sign-on the pool does not sign on again for 5 minutes and answers `RUNTIME_MAPEPIRE_AUTH_FAILED` at once; a password change opens a new pool immediately.
- The client recognises a rejected sign-on only by the daemon's text "rejected the connection": mapepire-server sends no SQLSTATE for it. A daemon whose Toolbox messages are translated is not recognised, so its rejections neither start the back-off nor count as rejected sign-ons in the sign-on limits. An HTTP 403 when the WebSocket opens means a malformed `Authorization` header (for example a password that contains `:`, or an empty one), not a wrong password.
- One background sweeper closes jobs idle past the timeout while keeping `min_idle`. The app lifespan starts it and closes every pool on shutdown.
- The API runs one uvicorn worker because the pools live in process memory.

Transport:

- Always `wss://host:port/db/`, with IPv6 literals bracketed.
- With a pin set, CA and hostname verification are off. The certificate's SHA-256 is compared with the pin after the TLS handshake and before the WebSocket upgrade, which carries the Basic-auth credentials. A mismatch sends no password.
- Connections are direct. `HTTP_PROXY`, `HTTPS_PROXY` and `NO_PROXY` are ignored, for jobs and for the probe. The API must reach the Mapepire port (default `8076`) on each IBM i.
- A host name is looked up on a thread of its own, with the bound toolkit URLs have ([toolkits.md](../toolkits.md)): one lookup running per person and 4 in all, shared with toolkit and model provider URLs. The person is the connection's owner for its jobs, and the caller for probe, add, check and update. A lookup of another of the person's hosts waits up to half a second for theirs. When the lookups are still taken, the job does not open (`RUNTIME_MAPEPIRE_UNREACHABLE`: "the server is busy looking up other addresses; try again in a moment"), and probe, add, check and update say the same. A name that does not resolve within 3 seconds reads as an unreachable host: a host name whose lookup takes 3 to 10 seconds used to connect and is now refused, so store its IP address instead. An IP address is not looked up. Each address the name has is tried in turn: the next after any failure before the TLS handshake completes, never after a certificate or TLS failure, so the credentials go only to an address that passed the pin or the CA check. The name stays the TLS server name (SNI, and the CA's hostname check). Add, check and update look the host up once and sign on at the address that presented the certificate. Four people whose names never resolve hold all four lookups for as long as their resolvers retry, and every name-based job open, toolkit and provider URL check is then refused at once; connections stored by IP address are not affected.
- Replies are not compressed (the client does not offer permessage-deflate). A reply larger than 16 MiB closes the job.
- Before it parses a reply, the client estimates the memory the reply will take. One result may take 64 MiB. Each call holds 1 MiB on its own; past that, it draws on its person's share of 128 MiB (a service account counts as its owner), and all shares together are capped at 512 MiB. A run that nobody started (a schedule's, a Company Task's or a Routine's) draws on the share of the person who owns the schedule, Task or Routine. Runs that no active person owns use one share together. One person's results alone never get another person's query refused. Four people who each fill their share do fill the 512 MiB, and a fifth person's large result is then refused until some of that memory is free. A result keeps its share until the last object holding its rows is freed: for an agent, once every tool call of the model's turn has returned. Checks that copy rows out of a result (manifest and authority checks) get 128 KiB each, so they never draw on the shared memory, and a manifest diff runs at most 8 of them at a time; one that waits more than 30 s for its turn is not run. A person's diffs, applies and binds run their checks two at a time; each checks at most 2,000 declared requirements, tools and objects, and 2,000 authority requirements; and requests over 4 MiB are refused by the API's body limit (N6) ([agent-builder.md](../agent-builder.md)). A reply that does not fit is refused without being parsed, with `RUNTIME_RESULT_TOO_LARGE`, and the job is kept. Over 64 MiB, the message says to ask for fewer columns or rows; when the share or the 512 MiB is in use, it says to run the query again later (`details.retry_later`). Nothing waits for memory to free up.
- A reply with more than 8,000 columns or 2,000 output parameters (the IBM i limits) closes the job.
- The daemon sends one reply per request. A frame that no request is waiting for, or that does not parse, closes the job. When no request is in flight and no late reply is owed, the frame is not parsed. The exception is the one late reply to a request that timed out or was cancelled, which is dropped.

## Exploration

`ixora explore [-c <connection>] <op>` calls `POST /connections/{ref}/explore` (scope `connections:run`). Without `-c`, the CLI uses the caller's default connection from `GET /connections:default`.

- Own connections only: an admin who names another owner's connection gets 403 `connection_not_owned`.
- Operations: `schemas`, `tables`, `columns`, `related`, `describe`, `validate`, `sql`, `services`, `tool` (one SQL tool from a manifest, resolved as apply resolves it).
- The job keeps the connection's JDBC options, but `access=all` is lowered to `read call`.
- Caller SQL (`sql`, and the statement a `tool` runs) must pass `require_explore_sql`: one SELECT, WITH or VALUES statement; no CALL; no data-change table reference; no `U&"..."` identifiers; no `NEXT VALUE FOR`; none of the deny-listed side-effect routines. The list is in [docs/agent-runtime/README.md#exploration](../agent-runtime/README.md#exploration).
- `run_cl` and `run_write_tool` are refused. A manifest tool that is disabled or is a write tool (`security.readOnly: false`) is refused before the connection is touched.
- `describe` needs `SCHEMA.OBJECT`.
- Explore pool: max 2 jobs, min idle 0, 10-second acquire timeout.
- A person (their service accounts included) has at most 4 explore requests open at once. Another is refused with 429 `rate_limited` before the connection is touched. A request stays open until its response has been read or its client has hung up: a response nobody reads would otherwise stay in the server, up to about 32 MiB each.
- `sql` and `tool` return 100 rows by default, capped at `IBMI_MAX_ROWS`.
- The password is revealed with vault purpose `explore` on every request that reaches the connection. It is never cached.
- Every request, refusals included, writes one `ibmi.explore` log line (principal, ref, connection id, op, tool, ok, outcome, rows, elapsed ms), without statement text or parameter values.
- Envelopes carry `meta.via: explore`. Exploration does not update `last_used_at`.

The read-only rule guards a building assistant against its own mistakes. It is not a boundary against the connection's owner, who holds the password.

## Several systems

- One instance can reach several IBM i systems through one connection per system and per-slot bindings. See [docs/federation.md](../federation.md).

## Related

- [security-model.md](security-model.md): what pinning, the vault binding and the statement gate guarantee, and their limits.
- [vault.md](vault.md): key placement, rotation, and what to do when a password no longer decrypts.
- [reference.md](reference.md): every connection route, refusal and variable.
