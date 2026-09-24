# Toolkits

A toolkit is an external MCP server stored on the instance, like `claude mcp add`. Manifest agents list toolkits under `tools.toolkits`, and every call an agent makes through one sends data to the toolkit's host, outside the instance.

Two manifest keys name tools, and they are different things:

| Key | What it names | Where calls run |
|---|---|---|
| `tools.toolsets` | Curated IBM i SQL bundles shipped with the platform (`ixora agents toolsets list`) | On the IBM i, through the connection bound to the agent's profile slot |
| `tools.toolkits` | External MCP servers stored on the instance (`ixora toolkits list`) | On the toolkit's host, outside the instance |

Code: `toolkits/` (`service.py` rules and storage, `router.py` routes, `ssrf.py` URL guard, `runtime.py` the agno `MCPTools` agents carry). Table: `ixora.toolkits`. Tests: `tests/unit/test_toolkits_ssrf.py`, `tests/http/test_toolkits_router.py`, `tests/tools/test_toolkits_runtime.py`, `tests/integration/test_toolkits_service.py`, `tests/integration/test_toolkits_attach.py`.

## Add one

```bash
ixora toolkits add github https://api.githubcopilot.com/mcp/ --header Authorization --confirm create_issue
ixora toolkits test github        # connect and list the tools agents get
```

`--header <Name>` prompts for the value, masked. For scripts, pipe `Name: value` lines to `--header-stdin`. Values never go on the command line. The CLI reference is `docs/runtime/toolkits.md` in the ixora-cli repo.

## The model

A toolkit has:

| Field | Meaning |
|---|---|
| `name` | Unique on the instance: a lower-case letter, then up to 31 lower-case letters, digits, or `_`. `web` is reserved |
| `owner` | The person who added it. A toolkit added through a service account belongs to the account's owner |
| `url` | The server's endpoint. Every caller can read it: put credentials in headers, never in the URL. See [URL rule](#url-rule) |
| `transport` | `streamable-http` (default) or `sse` |
| `include_tools` | Only these tools; `null` means every tool the server offers |
| `exclude_tools` | Tools to leave out |
| `confirm` | Tools that pause the run for approval (agno's `requires_confirmation`) |
| `tool_name_prefix` | Prefix of the names agents see: `<prefix>_<tool>`. Up to 32 letters, digits, `_`, or `-`. Defaults to the toolkit's name; `""` means none |
| `timeout_seconds` | 1 to 300, default 30 |
| `shared` | Every applier may use it. Only an admin sets it |
| `header_names` | The HTTP headers sent to the server. Values live in the vault and are never returned |

`include_tools`, `exclude_tools`, and `confirm` use the server's tool names, without the prefix.

Who may do what:

| Action | Who |
|---|---|
| Add | Anyone; the adder owns it. With `IXORA_MEMBER_TOOLKITS=false`, only admins (members get 403 `member_toolkits_disabled`). Toolkits members added before keep working, and their owners can still update or remove them |
| Update, remove | The owner or an admin (403 `not_toolkit_owner`) |
| Share (`shared: true`) | An admin (403 `admin_required`) |
| Read | Everyone: every definition, with header names and never their values |
| Test | Anyone who may use it (403 `not_toolkit_owner` otherwise) |
| Use in a manifest | The applier owns it, it is shared, or the applier is an admin |

The use rule is checked when the manifest is applied and again each time the agent loads, against the applier's current role and the toolkit's current `shared` flag. A toolkit that fails it at load is left out of the run with a warning.

## Credentials: runs use the owner's header values

Every run sends the **toolkit owner's** header values, whoever runs the agent. This is the same model as bindings, where every run of an agent uses the bound connection's stored password. So:

- An agent you apply with your toolkit calls the server with your credential when anyone runs it. Every member can run every agent.
- A shared toolkit lends its owner's credential to every agent that lists it.
- An admin may put any toolkit in an agent, including a member's unshared one. That agent's runs use the member's credential.

Share a toolkit, or put it in an agent others run, only when that credential may act for them. The vault audit (`ixora.vault_audit`, purpose `toolkit.header`) records each reveal with the calling principal and the agent: one row per header per run.

A disabled owner's toolkit does not run, as a binding on a disabled owner's connection refuses:

- Its header values are never revealed.
- Agents that list it load without it (a WARNING names the toolkit and the owner), and their runs go on without its tools.
- `test` answers 409 `toolkit_owner_disabled`.

The toolkit and its values stay. Enabling the owner again restores it. To replace it, apply the agents with another toolkit, then an admin removes the disabled owner's toolkit.

Header values:

- Travel only in request bodies (`headers: {Name: value}`) and are never returned or logged.
- Are sealed in the vault as kind `toolkit.header`, owned by the toolkit's owner, named `<toolkit id>/<header name in lower case>`, and bound to the toolkit id, the header name, and the URL. They are revealed with those fields rebuilt from the toolkit row. A row pointed at another URL outside ixora therefore fails to decrypt, and nothing is sent: `test` answers 409 `credential_unreadable`, and a run goes on without the toolkit.
- Must all be sent again when the URL changes (400 `toolkit_headers_required` names the missing ones).
- Are deleted with the toolkit.

`Host`, `Content-Length`, `Content-Type`, `Connection`, `Transfer-Encoding`, `Mcp-Session-Id`, and `Mcp-Protocol-Version` are set by the client and refused as header names.

## URL rule

The API server opens the connection, so the URL is checked on add, on an update that changes it, on test, and again each time a run connects (`toolkits/ssrf.py`).

- **Always:** `http` or `https`, a host, no user name or password, no fragment.
- **When the toolkit's owner is not an admin:**
  - `https` only;
  - the host is not one of this stack's services: `localhost`, `agentos-db`, `agentos-api`, `agentos-api-multi`, `carbon-ui`, `opensearch`, `rag-api`, and the configured `DB_HOST`;
  - every address the host resolves to is public. Loopback, private (RFC 1918, `fc00::/7`), link-local (`169.254.0.0/16` including the cloud metadata address, `fe80::/10`), CGNAT (`100.64.0.0/10`), unspecified, multicast, and reserved addresses are refused, as is a host that does not resolve;
  - an IPv6 address that carries an IPv4 address (IPv4-mapped `::ffff:0:0/96`, IPv4-compatible `::a.b.c.d`, NAT64 `64:ff9b::/96`, 6to4 `2002::/16`, Teredo `2001::/32`) is public only when that IPv4 address is. Local-use NAT64 (`64:ff9b:1::/48`) is always refused: where it carries the IPv4 address depends on the network.
- **When the owner is an admin:** any `http` or `https` URL, private addresses included.

The owner's current role decides, not the caller's:

- An admin cannot put a private URL on a member's toolkit.
- An admin's toolkit on a private address stops connecting when its owner is demoted. A disabled owner's toolkit does not run at all (see [Credentials](#credentials-runs-use-the-owners-header-values)).

Refusals are 400 `toolkit_url_refused`, with the reason in `detail` (`https is required`, `api.example resolves to a private address`, `agentos-db is a service of this stack`).

**Residual risk.**

- DNS can answer differently between the check and the connection (DNS rebinding). A host that resolved to a public address at the check can resolve to a private one when the MCP client connects. The check at connect time narrows the window but does not close it.
- Redirects cannot move a call to another host. The MCP client sends every request with redirects off and follows a redirect only within the endpoint's own origin (same scheme, host, and port, or an `http` to `https` upgrade on the same host).

## stdio servers

The API does not run stdio MCP servers: that would start a process on the API server for any member. To use a stdio server, run it as a sidecar that exposes it over HTTP (for example an MCP stdio-to-HTTP proxy in its own container on the stack's network), and add the sidecar's URL. A sidecar on a private address needs an admin to add it.

## Built-in `web`

`web` is the Parallel web search provider (`agents/utils/web_context.py`). `GET /toolkits` lists it first, with `builtin: true`, `owner: null`, and `shared: true`.

- Every manifest may list it by name. It takes no options.
- It attaches the provider's `query_web` tool: a sub-agent that searches `search.parallel.ai` and answers with citations. It uses the instance's `PARALLEL_API_KEY` when set, and the keyless endpoint otherwise.
- `POST /toolkits/web/test` connects to nothing. It returns `query_web`, the tool agents get.
- Adding a toolkit named `web` is 409 `toolkit_name_reserved`. Changing or removing it is 409 `toolkit_builtin`.

## Routes

| Route | Success | Refusals |
|---|---|---|
| `GET /toolkits` | 200, `web` first, then by name | — |
| `GET /toolkits/{name}` | 200, with `agents`: the agents whose current config uses it | 404 `toolkit_not_found` |
| `POST /toolkits` | 201 | 422 `invalid_toolkit` · 400 `toolkit_url_refused` · 403 `member_toolkits_disabled`, `admin_required` · 409 `toolkit_name_taken` (with `owner`), `toolkit_name_reserved` · 503 `vault_unavailable` |
| `PATCH /toolkits/{name}` | 200. Only the fields sent change; `include_tools: null` means every tool; `headers` sets or replaces values; `remove_headers` removes them | 404 · 403 `not_toolkit_owner`, `admin_required` · 409 `toolkit_builtin` · 400 `toolkit_url_refused`, `toolkit_headers_required` · 422 · 503 |
| `DELETE /toolkits/{name}` | 204 | 404 · 403 `not_toolkit_owner` · 409 `toolkit_builtin`, `toolkit_in_use` (`detail`: `used by the current config of: a, b`; `agents` lists them) |
| `POST /toolkits/{name}/test` | 200 `{name, host, tools: [{name, agent_name, description, confirm}], missing}` | 404 · 403 `not_toolkit_owner` · 400 `toolkit_url_refused`, `toolkit_unreachable` · 409 `credential_unreadable`, `toolkit_owner_disabled` |

A body with a wrong type or an unknown key is 422 `invalid_request`. A body that breaks a toolkit rule (name, transport, prefix, timeout, header, a `null` field) is 422 `invalid_toolkit`.

Members hold `toolkits:read`, `toolkits:write`, and `toolkits:delete`. The handlers enforce ownership and the admin-only parts: sharing and private addresses.

`test` connects without the stored filters, lists the server's tools, applies the filters itself, and closes. `missing` lists the names in `include_tools`, `exclude_tools`, or `confirm` that the server does not offer. agno refuses to build a toolkit whose `include_tools` or `exclude_tools` name a missing tool, so such a toolkit is left out of every run until the filter is fixed. A missing `confirm` name only logs a warning: the toolkit still attaches, and that entry has no effect.

An unreachable server is 400 `toolkit_unreachable`, like a connection's unreachable daemon (`signon_failed`). A 5xx would make the SDK retry, and each retry would reveal the owner's header values again.

## In a manifest

```yaml
tools:
  toolsets: [daily_health]            # IBM i SQL, runs on the profile slot's connection
  toolkits:
    - web
    - name: github
      include_tools: [search_issues, create_issue]
      confirm: [create_issue]
```

A reference only narrows the stored toolkit:

- Its `include_tools` must be tools the toolkit offers: inside the toolkit's `include_tools` when set, and never in its `exclude_tools`.
- Its `exclude_tools` and `confirm` are added to the toolkit's.
- It never changes the URL or the credentials.

Compile refuses (400 `manifest_invalid`) an unknown name, a name listed twice, options on `web`, a toolkit the applier may not use, and an `include_tools` that widens.

Apply stores the references as `dependencies.toolkits: [{id, name, include_tools, exclude_tools, confirm}]` (`web` is `{id: "builtin:web", name: "web"}`). It never stores the URL or header values there.

The toolkits are part of the definition's digest and of its tool surface. A binding covers the surface its connection's owner agreed to. When anyone but a bound connection's owner adds a toolkit or changes its filters, that slot reads as unbound until the connection's owner binds it again: the agent could now send what it reads on that connection to another host. Diff classes toolkit changes as `surface`.

Apply and diff report each toolkit of the definition that runs (diff: the would-be one) as `toolkits: [{name, owner, host, builtin}]`. The CLI prints one line per toolkit, for example `toolkit    github (alice) sends data to api.githubcopilot.com, outside this instance`.

## At run time

When agno loads a manifest agent (`app/_agent_load.py`), each toolkit its applier may still use is appended to the agent's tools as a fresh `IxoraMCPTools` (`toolkits/runtime.py`), an agno `MCPTools` with:

- `include_tools`: the stored list and the manifest's intersected (either one when only one is set);
- `exclude_tools` and `requires_confirmation_tools`: the stored and manifest lists joined;
- the stored transport, prefix, and timeout, and a header provider.

Loading never connects, so listing agents never reveals a header value. agno connects the toolkit when a run starts and closes it when the run ends:

1. Before connecting, `IxoraMCPTools.connect` checks the URL again, with the owner's current role.
2. It reveals the owner's header values once for the run.
3. Every session the run opens (the handshake and agno's per-run session for tool calls) sends those values to the checked URL. All of them close when the run ends.

A refused URL, a failed reveal, or an unreachable server leaves the toolkit out of that run; agno logs a warning and the run goes on. A toolkit whose row is gone, whose owner is disabled, or that its applier may no longer use, is left out with a warning; the agent still loads.

`confirm` tools pause the run through agno's `requires_confirmation`, the same pause `run_write_tool` uses.
