# Agent Runtime

Ixora runs IBM i agents unattended. An agent is a manifest. It runs under IBM i user
profiles held by the instance, never under credentials in the manifest or the
environment. Spec: `.project/agent-runtime/checkpoint-2026-09-22.md`. Decisions:
[DECISIONS.md](DECISIONS.md). Vault and threat model: [vault.md](vault.md).

```
ixora CLI ──Bearer <JWT | agno_pat_…>──▶ API
                             ├─ principals, sign-in, callers    auth/
                             ├─ vault (AES-256-GCM, key file)   vault/
                             ├─ connections (sign-on, TLS pin)  connections/
                             ├─ bindings, model wiring, guards  runtime/
                             ├─ manifest v2 apply/diff          app/manifest/
                             └─ IBMiToolkit ─▶ the tool slot's connection ─▶ IBM i
                                               (its binding, else the caller's default)
```

## Model

| Term | Meaning | Lives in |
|---|---|---|
| principal | A named user of the instance, `admin` or `member` | `ixora.principals` |
| sign-in key | `ixp_…`, shown once, stored as SHA-256; exchanged at `POST /auth/token` for a 15-minute access JWT | `ixora.sign_in_keys` |
| service account | An agno machine identity (`agno_pat_…`), minted by a principal with scopes that principal holds. It runs as `sa:<name>` (its own sessions and traces) and acts for its owner on IBM i | agno `agno_service_accounts` |
| owner | The principal (or `sa:<name>`) that first applied a stored agent: agno's `components.user_id`. Only the owner or an admin changes the agent; code agents have no owner | agno `components` |
| connection | One IBM i system + user profile + stored password + JDBC options + pinned certificate, owned by a principal | `ixora.connections`, password in `ixora.vault_secrets` |
| default connection | At most one per principal, never shared: it runs that principal's own agents (the versions they applied) and code-defined agents on slots no binding fills. The first connection a principal adds becomes it | `ixora.connections.is_default` |
| profile (slot) | The authority a set of an agent's tools needs, declared in the manifest with `requires` (optional guidance) | manifest → component config |
| binding | Slot → connection for every user and every schedule, and the tool surface (tools, statements, slot of each) its owner agreed to run. Only the connection's owner can bind it or replace it (or an admin, with their own connection) | `ixora.agent_bindings` |
| wiring | Bindings and the model override: instance state that survives applies. A binding survives an apply by its owner and any apply that keeps the tool surface; after anyone else changes the tools, the slot reads unbound until the owner binds it again | `ixora.agent_bindings`, `ixora.agent_wiring` |
| version | An agno component version; apply creates one only when the definition changed, stamped with who applied it (`metadata.ixora.applied_by`) | agno `component_configs` |

## One tool call

1. agno injects the calling `agent` into the toolkit method.
2. The tool's slot comes from the stored definition on that agent
   (`ibmi_tool_profiles`, else `tools.profile`, else the single slot). Caller-supplied
   run `dependencies` cannot change it.
3. The slot runs on its binding when one covers the object that calls: a stored
   agent must run the surface the binding's owner bound (not another version), and
   a code agent's id must not also name a stored component. Otherwise it runs on
   the caller's default connection when the agent is covered for them: code-defined,
   or its running version was applied by them. The caller is the request's
   principal when the run's `user_id` names it (`local` under `IXORA_AUTH=none`);
   a run with no such principal, such as a WebSocket run, has no caller and uses
   bindings only. Otherwise the call is
   refused, naming `ixora agents bind …` and, when their default would cover the
   agent, `ixora connections default <name>`. A scheduled run never uses a
   default. A service account's run (`user_id` `sa:<name>`) has its owner as the
   caller. A binding whose connection's owner is disabled refuses the call
   (`RUNTIME_PROFILE_UNBOUND`, naming `connection_owner_disabled` and the rebind
   command). The connections service returns a cached target: pinned TLS server,
   JDBC options, pool key `conn:<id>:v<credential_version>`. A cache miss decrypts
   the password and writes an audit row naming the principal, what acted for them
   (`via`: `sa:<name>` or `__scheduler__`), the agent, and the run.
4. The statement gate follows the connection's `access`: `read only` (SELECT/WITH/VALUES),
   `read call` (plus CALL), `all` (no lexical gate).
5. The envelope records `ran_as: USER@SYSTEM`, the connection name, and `via`
   (`binding` or `default`). The run records who asked.

Tools declared `security.readOnly: false` run only through `run_write_tool`, which
pauses the run for approval (`ixora agents pending`, `ixora agents continue <run> --confirm`).

## Exploration

`POST /connections/{ref}/explore` runs one toolkit operation (schemas, tables,
columns, related, describe, validate, sql, services, or a manifest's SQL tool) as
one of the caller's own connections, outside any agent run. It uses the
connection's profile, JDBC options, and library list, with `access` capped at
`read call`, on a pool of its own (`conn:<id>:v<n>:explore`, two jobs, a 10 s wait
for a free one). Caller SQL runs only as one SELECT, WITH, or VALUES statement
with no CALL, no data-change table reference, and none of the denied routines
(QCMDEXC, HTTP functions, SEND_EMAIL, GENERATE_SPREADSHEET, GENERATE_PDF,
IFS_RENAME, IFS_UNLINK, RECEIVE_DATA_QUEUE, REMOVE_USER_INDEX_ENTRY, MQSEND,
MQRECEIVE*, REPLY_INQUIRY_MESSAGES, CHANGE_USER_PROFILE, the validation list
entry functions, and NEXT VALUE FOR); that list is a guardrail and not
complete. Each request that reaches the connection reveals the password with
purpose `explore` (one audit row), and every request, refusals included, writes
one `ibmi.explore` log line without statement text. Results are Envelopes with
`meta.via: explore`. This read-only rule protects against the building
assistant's mistakes; it is not a boundary against the connection's owner.

## Runs and schedules

`POST /agents/{id}/runs` is refused before the agent loads when a slot neither a
binding nor the caller's default fills (`409 profile_unbound`); a run pinned to a
version is left to its tool calls, which judge that version. A single user needs
no bind for the agents they apply and those shipped with the instance: their first
connection is their default. Bind for other users, for a service profile, and for
schedules. Scheduled runs use
bindings only: creating a schedule (`POST /schedules`, or a `PATCH` of its
endpoint or method) for an agent with a slot no binding fills is refused (`409
bindings_required`), and so is the scheduler's own run of it. A code-defined team
or workflow is checked through every IBM i agent it runs; a stored one's members
are known only when it runs, so its unbound slots are refused by each tool call.
`ixora agents get` shows each slot's effective connection for you and whether the
agent is schedulable.

## Owners and models

- `POST /manifests:apply` stamps the owner when it creates an agent: the caller's
  name, or `sa:<name>` for a service account. Any later apply, and
  `POST /agents/{id}/versions/{v}/current` (rollback), is refused to anyone but the
  owner or an admin (`403 not_agent_owner`), as agno's own component routes do. An
  unowned stored agent is admin-only to change. Every caller holding the route
  scope still sees and runs the agent.
- `PUT /agents/{id}/model` (`ixora agents set-model`) sets or, with
  `{"model": null}`, clears the agent's default model. Only the owner or an admin
  may; code agents are admin-only.
- `POST /agents/{id}/runs` takes an optional form field `model`: a catalog model
  for that one run (`ixora agents run <id> --model <provider:id>`). A model outside
  the catalog is refused (`400 model_not_in_catalog`), and one that cannot be built
  `400 model_unavailable`. It applies to the run's copy of the agent only.

## Commands

| Command | Job |
|---|---|
| `ixora connections add \| list \| get \| check \| update \| remove` | Stored sign-ons (add shows the certificate and asks to trust it) |
| `ixora connections default [<name> \| --clear]` | Show, set, or clear your default connection |
| `ixora agents apply \| diff <manifest \| dir>` | Send the definition; new version only if changed; change classes; authority findings |
| `ixora agents bind <agent> [slot=]<connection>…` | Fill profile slots for every user and schedule |
| `ixora agents get \| versions \| rollback \| set-model` | Operate: bindings, resolved model, history |
| `ixora login \| logout \| whoami \| ui` | Sign in (password or one-time code), sign out, who you are, open the UI signed in |
| `ixora users list \| invite \| role \| disable \| enable \| reset` | The people who sign in (admin) |
| `ixora sa scopes \| create \| list \| revoke \| rotate` | Service accounts for CI and products (per-agent scopes: `agents:<id>:run`) |
| `ixora secrets set \| list \| remove` | Instance secrets such as provider API keys (admin; applied at restart) |
| `ixora explore -c <connection> schemas \| tables \| columns \| related \| describe \| validate \| sql \| services \| tool` | Read the IBM i as one of your connections, read-only, to build agents |

## Known limits (prototype)

- Authority checks and static checks are warn-only and best effort. `unknown` means
  the check could not run, not that the authority is missing.
- The IBM service authority map covers 40 services (`app/manifest/ibm_services.py`);
  other IBM routines get a reference note that points at their documentation.
  Findings checked as a profile with `*ALLOBJ` carry a note.
- Learning memory uses one shared namespace.
- `explore` schemas and tables list at most 100 rows (flagged `truncated`);
  validate only parses, with the connection's naming; describe needs `read call`
  or `all`; the deny-list is not a complete list of routines with side effects.
- The CLI's `stack install|start` path was verified with generated files and tests.
  It was not run live, because its compose project name `ixora` collides with the
  real local stack. The sandbox (`dev/sandbox/`) is the tested path.
