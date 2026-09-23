# Agent Runtime

Ixora runs IBM i agents unattended. An agent is a manifest. It runs under IBM i user
profiles held by the instance, never under credentials in the manifest or the
environment. Spec: `.project/agent-runtime/checkpoint-2026-09-22.md`. Decisions:
[DECISIONS.md](DECISIONS.md). Vault and threat model: [vault.md](vault.md).

```
ixora CLI ──Bearer ixp_…──▶ API
                             ├─ principals + access tokens      auth/
                             ├─ vault (AES-256-GCM, key file)   vault/
                             ├─ connections (sign-on, TLS pin)  connections/
                             ├─ bindings, model wiring, guards  runtime/
                             ├─ manifest v2 apply/diff          app/manifest/
                             └─ IBMiToolkit ─▶ connection bound to the tool's slot ─▶ IBM i
```

## Model

| Term | Meaning | Lives in |
|---|---|---|
| principal | A named user of the instance, `admin` or `member` | `ixora.principals` |
| access token | `ixp_…`, shown once, stored as SHA-256 | `ixora.access_tokens` |
| connection | One IBM i system + user profile + stored password + JDBC options + pinned certificate, owned by a principal | `ixora.connections`, password in `ixora.vault_secrets` |
| profile (slot) | The authority a set of an agent's tools needs, declared in the manifest with `requires` (guidance) | manifest → component config |
| binding | Slot → connection, and the tool surface (tools, statements, slot of each) its owner agreed to run. Only the connection's owner can bind it or replace it (or an admin, with their own connection) | `ixora.agent_bindings` |
| wiring | Bindings and the model override: instance state that survives applies. A binding survives an apply by its owner and any apply that keeps the tool surface; after anyone else changes the tools, the slot reads unbound until the owner binds it again | `ixora.agent_bindings`, `ixora.agent_wiring` |
| version | An agno component version; apply creates one only when the definition changed | agno `component_configs` |

## One tool call

1. agno injects the calling `agent` into the toolkit method.
2. The tool's slot comes from the stored definition on that agent
   (`ibmi_tool_profiles`, else `tools.profile`, else the single slot). Caller-supplied
   run `dependencies` cannot change it.
3. The slot's binding names a connection, and must cover the object that calls: a
   stored agent must run the surface the binding's owner bound (not another version),
   and a code agent's id must not also name a stored component. The connections service returns a cached
   target: pinned TLS server, JDBC options, pool key `conn:<id>:v<credential_version>`.
   A cache miss decrypts the password and writes an audit row naming the principal,
   agent, and run.
4. The statement gate follows the connection's `access`: `read only` (SELECT/WITH/VALUES),
   `read call` (plus CALL), `all` (no lexical gate).
5. The envelope records `ran_as: USER@SYSTEM` and the connection name. The run
   records who asked.

Tools declared `security.readOnly: false` run only through `run_write_tool`, which
pauses the run for approval (`ixora agents pending`, `ixora agents continue <run> --confirm`).

## Commands

| Command | Job |
|---|---|
| `ixora connections add \| list \| get \| check \| update \| remove` | Stored sign-ons (add shows the certificate and asks to trust it) |
| `ixora agents apply \| diff <manifest \| dir>` | Send the definition; new version only if changed; change classes; authority findings |
| `ixora agents bind <agent> [slot=]<connection>…` | Fill profile slots |
| `ixora agents get \| versions \| rollback \| set-model` | Operate: bindings, resolved model, history |
| `ixora tokens create \| list \| revoke`, `ixora whoami` | Principals and access tokens (admin) |
| `ixora secrets set \| list \| remove` | Instance secrets such as provider API keys (admin; applied at restart) |

## Known limits (prototype)

- carbon-ui needs the token pasted into its settings in `token` mode.
- Authority checks and static checks are warn-only and best effort. `unknown` means
  the check could not run, not that the authority is missing.
- Learning memory uses one shared namespace.
- The CLI's `stack install|start` path was verified with generated files and tests.
  It was not run live, because its compose project name `ixora` collides with the
  real local stack. The sandbox (`dev/sandbox/`) is the tested path.
