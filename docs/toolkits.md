# Toolkits

A toolkit is an external service an agent calls: an MCP server stored on the instance, like `claude mcp add`, or one of two built-ins: `web`, and `slack` when the instance has a Slack token. Manifest agents list toolkits under `toolkits`, and every call an agent makes through one sends data to the toolkit's host, outside the instance.

Two manifest keys name tools, and they are different things:

| Key | What it names | Where calls run |
|---|---|---|
| `prebuilt` | Ready-made database tools for a source: the curated IBM i SQL toolsets (`ixora agents toolsets list`), or a Toolbox type's prebuilt toolsets (`ixora agents prebuilt <type>`) | On the database, through the connection of the source |
| `toolkits` | External MCP servers stored on the instance (`ixora toolkits list`) | On the toolkit's host, outside the instance |

Code: `toolkits/` (`service.py` rules and storage, `router.py` routes, `ssrf.py` URL guard, `runtime.py` the agno `MCPTools` agents carry). Table: `ixora.toolkits`. Tests: `tests/unit/test_toolkits_ssrf.py`, `tests/http/test_toolkits_router.py`, `tests/tools/test_toolkits_runtime.py`, `tests/integration/test_toolkits_service.py`, `tests/integration/test_toolkits_attach.py`.

## Add one

```bash
ixora toolkits add github https://api.githubcopilot.com/mcp/ --header Authorization --confirm create_issue
ixora toolkits test github        # connect and list the tools agents get
ixora toolkits add jira https://jira.acmedev.example.com/mcp --scope instance   # admin: for everyone
```

`--header <Name>` prompts for the value, masked. For scripts, pipe `Name: value` lines to `--header-stdin`. Values never go on the command line. The CLI reference is `docs/runtime/toolkits.md` in the ixora-cli repo.

## Scopes

Every toolkit lives in one scope:

| Scope | Holds | Who adds, changes, removes | Who sees and uses it |
|---|---|---|---|
| `builtin` | `web`, and `slack` while `SLACK_TOKEN` is set | The image | Everyone |
| `instance` | Toolkits for everyone | Admins | Everyone, URL included |
| `personal` | One person's toolkits | Anyone adds their own; only the owner changes it; the owner or an admin removes it | The owner; admins list and remove it |

- **Names are unique within a scope**: once among instance toolkits, once per person among personal ones. `web` and `slack` are reserved.
- **A name resolves for the caller**, and at apply for the applier: their personal toolkit, then the instance one, then the built-in one. `?scope=` (API) or `scope:` (manifest) picks one.
- **Another person's personal toolkit is 404 to a member**, never 403: its name and URL do not leak. Admins address it with `?owner=<person>`; they may remove it but not change or use it.
- **`IXORA_MEMBER_TOOLKITS=false`** stops members adding personal toolkits (403 `member_toolkits_disabled`). Instance toolkits, and members' existing personal ones, keep working.

## The model

A toolkit has:

| Field | Meaning |
|---|---|
| `name` | Unique within its scope: a lower-case letter, then up to 31 lower-case letters, digits, or `_`. `web` and `slack` are reserved |
| `scope` | `personal`, `instance`, or `builtin` (`web` and `slack` only) |
| `owner` | The person whose personal toolkit it is; `null` otherwise. A toolkit added through a service account belongs to the account's person |
| `added_by` | The admin who added an instance toolkit; `null` otherwise |
| `url` | The server's endpoint. Everyone who can read the toolkit reads it (everyone, for an instance toolkit): put credentials in headers, never in the URL. See [URL rule](#url-rule) |
| `transport` | `streamable-http` (default) or `sse`; `null` for `slack`, which is not an MCP server |
| `include_tools` | Only these tools; `null` means every tool the server offers |
| `exclude_tools` | Tools to leave out |
| `confirm` | Tools that pause the run for approval (agno's `requires_confirmation`) |
| `tool_name_prefix` | Prefix of the names agents see: `<prefix>_<tool>`. Up to 32 letters, digits, `_`, or `-`. Defaults to the toolkit's name; `""` means none |
| `timeout_seconds` | 1 to 300, default 30 |
| `header_names` | The HTTP headers sent to the server. Values live in the vault and are never returned |

`include_tools`, `exclude_tools`, and `confirm` use the server's tool names, without the prefix.

An agent may use its applier's personal toolkits, instance toolkits, and the built-in ones. Admins do not use other people's personal toolkits. The rule is checked when the manifest is applied, and again each time the agent loads: a personal toolkit attaches only while its owner is enabled and applied the version that runs. A toolkit that fails the check at load is left out of the run with a warning.

## Credentials: runs use the stored header values

Every run sends the toolkit's stored header values, whoever runs the agent. This is the same model as a source's connection, where every run of an agent uses that connection's stored password. So:

- A personal toolkit in an agent you apply calls the server with your credential when anyone runs that agent. Every member can run every agent.
- An instance toolkit's values belong to the instance. Disabling the admin who added it does not stop it.

Put a personal toolkit in an agent others run only when your credential may act for them. The vault audit (`ixora.vault_audit`, purpose `toolkit.header`) records each reveal with the calling principal and the agent: one row per header per run. It does not record the run id: agno opens the MCP handshake, which needs the values, before a run context reaches the toolkit, and moving the reveal to the first tool call would take a second reveal per run.

A disabled owner's personal toolkit does not run, as a source on a disabled owner's connection refuses:

- Its header values are never revealed.
- Agents that list it load without it (a WARNING names the agent, the toolkit, and the owner), and their runs go on without its tools.
- `test` answers 409 `toolkit_owner_disabled`.

The toolkit and its values stay. Enabling the owner again restores it. To replace it, apply the agents with another toolkit, then an admin removes the disabled owner's toolkit.

Header values:

- Travel only in request bodies (`headers: {Name: value}`) and are never returned or logged.
- Are sealed in the vault as kind `toolkit.header`, owned by the toolkit row's owner (for an instance toolkit, the admin who added it), named `<toolkit id>/<header name in lower case>`, and bound to the toolkit id, the header name, and the URL. They are revealed with those fields rebuilt from the toolkit row. A row pointed at another URL outside ixora therefore fails to decrypt, and nothing is sent: `test` answers 409 `credential_unreadable`, and a run goes on without the toolkit.
- Must all be sent again when the URL changes (400 `toolkit_headers_required` names the missing ones).
- Are deleted with the toolkit.
- Are masked in every log line, so they are bounded: at most 20 headers per toolkit, each value at most 8,192 characters with no control character other than a tab, and at most 50 personal toolkits per person. Each of these limits is a 422 `invalid_toolkit` that names it. A person also keeps at most 256 stored secrets in all (connection passwords and header values): past that, adding one is a 409 `credential_unreadable` whose message names the limit. Stored runs and traces are not masked with a person's header values, only with an instance toolkit's ([architecture.md](architecture.md#redaction)).

`Host`, `Content-Length`, `Content-Type`, `Connection`, `Transfer-Encoding`, `Mcp-Session-Id`, and `Mcp-Protocol-Version` are set by the client and refused as header names.

## URL rule

The API server opens the connection, so the URL is checked on add, on an update that changes it, on test, and again each time a run connects (`toolkits/ssrf.py`).

- **Always:** `http` or `https`, a host, no user name or password, no fragment. On add and on an update that changes it, no query string either (`the URL must not carry a query string: a key goes in a header`): a key in `?api_key=` would be shown to every reader.
- **For a member's personal toolkit:**
  - `https` only;
  - the host is not one of the instance's own services: `localhost`; `agentos-db`, `agentos-api`, `carbon-ui`, `opensearch` and `rag-api` (repo compose file); `db`, `api` and `ui` (release compose file); and the configured `DB_HOST`;
  - the host is not the container host's gateway: not `host.docker.internal`, `host.containers.internal` or `gateway.docker.internal`, and no address it resolves to is the default route's gateway of the API's container. The host publishes this instance's own ports, so a member's toolkit cannot reach an MCP server that runs on the Docker or Podman host; an admin's can;
  - every address the host resolves to is public. Loopback, private (RFC 1918, `fc00::/7`, site-local `fec0::/10`), link-local (`169.254.0.0/16` including the cloud metadata address, `fe80::/10`), CGNAT (`100.64.0.0/10`), unspecified, multicast, and reserved addresses are refused, as is a host that does not resolve;
  - an IPv6 address that carries an IPv4 address (IPv4-mapped `::ffff:0:0/96`, IPv4-translated `::ffff:0:0:0/96`, IPv4-compatible `::a.b.c.d`, NAT64 `64:ff9b::/96`, 6to4 `2002::/16`, Teredo `2001::/32`) is public only when that IPv4 address is. Local-use NAT64 (`64:ff9b:1::/48`) is always refused: where it carries the IPv4 address depends on the network.
- **For an instance toolkit, or an enabled admin's personal toolkit:** any `http` or `https` URL, private addresses included.

At run time the toolkit decides: its scope, and for a personal toolkit its owner's current role. On add, update and test the caller counts too: a personal toolkit reaches private addresses only when its owner is an enabled admin and the caller's credential holds `agent_os:admin`, so an admin's service account with the member role gets a member's reach. An admin's personal toolkit on a private address stops connecting when its owner is demoted. A disabled owner's personal toolkit does not run at all (see [Credentials](#credentials-runs-use-the-stored-header-values)).

Refusals are 400 `toolkit_url_refused`, with the reason in `detail` (`https is required`, `api.example resolves to a private address`, `agentos-db is a service of this stack`, `host.docker.internal is the container host's gateway`).

The check looks the host up on a thread of its own, never on a thread that requests share. A host that does not resolve within 3 seconds is refused (`api.example did not resolve within 3 seconds`). A lookup counts against the person who chose the URL: the member who adds the toolkit, then its owner on update, test and connect. Each person has at most one lookup running, and 4 run in all; a lookup keeps its place until the resolver answers, even after its caller has been refused. Checks of the same person and host that start within half a second of a lookup share it, so runs that connect one person's toolkit at the same moment all keep it. They wait for it only until it is half a second old. A check of another of the person's hosts (another toolkit, or a job opening on one of their IBM i connections) waits for their running lookup while it is under half a second old, then looks again. Past either limit, a check is refused at once instead of waiting (`... another address lookup for the same person is running; try again`, `... too many address lookups are running; try again`). So one person's slow DNS cannot keep other people's toolkits out of their runs. A person's service accounts count as that person. The same applies to the URL checks for model providers (the admin who sets the URL) and knowledge uploads (the member who sends them), and to IBM i connection hosts ([auth/connections.md](auth/connections.md)): they all share the same lookups. For a toolkit held to public addresses, each connection the MCP client opens looks the host up again the same way, checks every address, and connects to one of those addresses, never to the host name. TLS still names the host, so the certificate check is unchanged.

**Residual risk.**

- DNS rebinding does not reach a private address: a toolkit held to public addresses connects only to an address it checked at that connect. This does not apply when the API server sends toolkit traffic through a proxy (`HTTPS_PROXY`): the proxy then looks the host up.
- Redirects cannot move a call to another host. The MCP client sends every request with redirects off and follows a redirect only within the endpoint's own origin (same scheme, host, and port, or an `http` to `https` upgrade on the same host).

## stdio servers

The API does not run stdio MCP servers: that would start a process on the API server for any member. To use a stdio server, run it as a sidecar that exposes it over HTTP (for example an MCP stdio-to-HTTP proxy in its own container on the stack's network), and add the sidecar's URL. A sidecar on a private address needs an admin to add it.

## Built-in `web`

`web` is the Parallel web search provider (`agents/utils/web_context.py`). `GET /toolkits` lists it first, with `scope: "builtin"`, `builtin: true`, and `owner: null`.

- Every manifest may list it by name. It takes no options.
- It attaches the provider's `query_web` tool: a sub-agent that searches `search.parallel.ai` and answers with citations. It uses the instance's `PARALLEL_API_KEY` when set, and the keyless endpoint otherwise.
- `POST /toolkits/web/test` connects to nothing. It returns `query_web`, the tool agents get.
- Adding a toolkit named `web` is 409 `toolkit_name_reserved`. Changing or removing it is 409 `toolkit_builtin`.

## Built-in `slack`

`slack` is agno's `SlackTools`, built by `slack_tools()` in `agents/utils/toolsets.py` from the instance's `SLACK_TOKEN`. It exists only while that variable is set. An admin stores the token as an instance secret; it applies at the next restart:

```bash
ixora secrets set SLACK_TOKEN     # a Slack bot token, xoxb-…
```

- **The token is an instance credential.** Every agent that lists `slack` reads and posts as the instance's Slack bot, whoever applied or runs the agent. Slack decides where the bot can read and post: its scopes and the channels it was invited to.
- Its tools: `send_message`, `send_message_thread`, `list_channels`, `get_channel_history`, `upload_file`, `download_file`. A manifest reference may narrow them with `include_tools`, `exclude_tools`, and `confirm`. Compile refuses a name `slack` does not offer.
- The manifest does not name a channel. Name it in the agent's instructions, for example `Post the summary to #ops`. The `channel` argument takes a name like `#ops` or an ID; `list_channels` finds IDs.
- Without `SLACK_TOKEN`, `GET /toolkits` does not list it, `GET /toolkits/slack` and `POST /toolkits/slack/test` answer 409 `toolkit_not_configured`, and compile refuses a manifest that names it. Each message names the fix.
- An agent applied while `SLACK_TOKEN` was set, on an instance restarted without it, loads without `slack`; a WARNING names the agent.
- `POST /toolkits/slack/test` calls nothing. It returns the tools above.
- Adding a toolkit named `slack` is 409 `toolkit_name_reserved`, whether or not `SLACK_TOKEN` is set. Changing or removing it is 409 `toolkit_builtin`.

## Routes

Every route that takes a name resolves it for the caller. `?scope=personal|instance|builtin` picks a scope; `?owner=<person>` (admin only, implies `scope=personal`) addresses another person's personal toolkit. A member sending `owner` or `all` gets 403 `admin_required`.

| Route | Success | Refusals |
|---|---|---|
| `GET /toolkits?scope=&owner=&all=` | 200: the built-in toolkits first (`web`, then `slack` while `SLACK_TOKEN` is set), then the instance toolkits and the caller's personal ones, by name. `all=true` (admin) adds everyone's personal toolkits | 403 `admin_required` |
| `GET /toolkits/{name}?scope=&owner=` | 200, with `agents`: the manifest agents whose current config uses it | 404 `toolkit_not_found` · 403 `admin_required` · 409 `toolkit_not_configured` (`slack` without `SLACK_TOKEN`) |
| `POST /toolkits` | 201. Body: `{name, url, scope?: "personal" \| "instance", transport?, include_tools?, exclude_tools?, confirm?, tool_name_prefix?, timeout_seconds?, headers?}`; `scope` defaults to `personal` | 422 `invalid_toolkit` · 400 `toolkit_url_refused` · 403 `member_toolkits_disabled`, `admin_required` (a member adding `instance`) · 409 `toolkit_name_taken` (within the scope; `owner` names the person for a personal one), `toolkit_name_reserved` · 503 `vault_unavailable` |
| `PATCH /toolkits/{name}?scope=&owner=` | 200. Only the fields sent change; `include_tools: null` means every tool; `headers` sets or replaces values; `remove_headers` removes them. The scope cannot change | 404 · 403 `not_toolkit_owner` (an admin changing another person's toolkit), `admin_required` (a member changing an instance toolkit) · 409 `toolkit_builtin` · 400 `toolkit_url_refused`, `toolkit_headers_required` · 422 · 503 |
| `DELETE /toolkits/{name}?scope=&owner=` | 204 | 404 · 403 `admin_required` (a member removing an instance toolkit) · 409 `toolkit_builtin`, `toolkit_in_use` (a manifest agent's current config names it; `detail`: `used by the current config of: a, b`; `agents` lists them) |
| `POST /toolkits/{name}/test?scope=&owner=` | 200 `{name, host, tools: [{name, agent_name, description, confirm}], missing}` | 404 · 403 `not_toolkit_owner` (another person's toolkit: only its owner uses it) · 400 `toolkit_url_refused`, `toolkit_unreachable` · 409 `credential_unreadable`, `toolkit_owner_disabled`, `toolkit_not_configured` |

A toolkit in a response is `{id, name, scope, owner, added_by, builtin, url, host, transport, include_tools, exclude_tools, confirm, tool_name_prefix, timeout_seconds, header_names, created_at, updated_at}`. Refusal details name the scope, for example `Toolkit 'github' (personal: alice) — only its owner can change it.`

A body with a wrong type or an unknown key is 422 `invalid_request`. A body that breaks a toolkit rule (name, transport, prefix, timeout, header, a `null` field) is 422 `invalid_toolkit`.

Members hold `toolkits:read`, `toolkits:write`, and `toolkits:delete`. The handlers enforce the scope rules and the admin-only parts: instance toolkits, `owner` and `all`, and private addresses.

`test` connects without the stored filters, lists the server's tools, applies the filters itself, and closes. `missing` lists the names in `include_tools`, `exclude_tools`, or `confirm` that the server does not offer. agno refuses to build a toolkit whose `include_tools` or `exclude_tools` name a missing tool, so such a toolkit is left out of every run until the filter is fixed. A missing `confirm` name only logs a warning: the toolkit still attaches, and that entry has no effect.

An unreachable server is 400 `toolkit_unreachable`, like a connection's unreachable daemon (`signon_failed`). A 5xx would make the SDK retry, and each retry would reveal the header values again.

## In a manifest

```yaml
prebuilt:
  - {source: system, toolsets: [daily_health]}   # IBM i SQL, runs on the source's connection
toolkits:
  - web
  - name: github
    include_tools: [search_issues, create_issue]
    confirm: [create_issue]
  - {name: jira, scope: instance}   # only this scope
  - name: slack                     # needs SLACK_TOKEN on the instance
    exclude_tools: [upload_file, download_file]
    confirm: [send_message]
```

Each name resolves for the applier: their personal toolkit, then the instance one, then the built-in one, or only `scope`. A reference only narrows the stored toolkit:

- Its `include_tools` must be tools the toolkit offers: inside the toolkit's `include_tools` when set, and never in its `exclude_tools`.
- Its `exclude_tools` and `confirm` are added to the toolkit's.
- It never changes the URL or the credentials.

Compile refuses (400 `manifest_invalid`) an unknown name (another person's personal toolkit is unknown), a name listed twice, options on `web`, an `include_tools` that widens, `slack` without `SLACK_TOKEN`, and a `slack` option that names a tool `slack` does not offer.

Apply stores the references as `dependencies.toolkits: [{id, name, scope, owner?, include_tools, exclude_tools, confirm}]`, with `owner` for a personal toolkit (`web` is `{id: "builtin:web", name: "web", scope: "builtin"}`; `slack` has `id: "builtin:slack"`). It never stores the URL or header values there.

The toolkits, with the scope each resolved to, are part of the definition's digest and of its tool surface. Diff classes toolkit changes as `surface`, for example `+ toolkit web (builtin)` or `toolkit github (personal: alice) → (instance)`.

Apply and diff report each toolkit of the definition that runs (diff: the would-be one) as `toolkits: [{name, scope, owner, host, builtin}]`. The CLI prints one line per toolkit, for example `toolkit    github (personal: alice) sends data to api.githubcopilot.com, outside this instance` or `toolkit    slack (builtin) sends data to slack.com, outside this instance`.

## At run time

When agno loads a manifest agent (`app/_agent_load.py`), each instance toolkit, `web`, and each personal toolkit of the version's applier whose owner is enabled is appended to the agent's tools as a fresh `IxoraMCPTools` (`toolkits/runtime.py`), an agno `MCPTools` with:

- `include_tools`: the stored list and the manifest's intersected (either one when only one is set);
- `exclude_tools` and `requires_confirmation_tools`: the stored and manifest lists joined;
- the stored transport, prefix, and timeout, and a header provider.

Loading never connects, so listing agents never reveals a header value. agno connects the toolkit when a run starts and closes it when the run ends:

1. Before connecting, `IxoraMCPTools.connect` checks the URL again, with the toolkit's scope and its owner's current role.
2. It reveals the header values once for the run.
3. Every session the run opens (the handshake and agno's per-run session for tool calls) sends those values to the checked URL. A toolkit held to public addresses connects each session to an address it checked at that connect. All of them close when the run ends.

A refused URL, a failed reveal, or an unreachable server leaves the toolkit out of that run; agno logs a warning and the run goes on. A toolkit whose row is gone, or a personal toolkit whose owner is disabled or did not apply the version that runs, is left out with a warning naming the agent; the agent still loads.

`web` attaches the provider's `query_web` tool. `slack` attaches a fresh `SlackTools` with the marker's `include_tools`, `exclude_tools`, and `confirm`, while `SLACK_TOKEN` is set; without it, `slack` is left out with a warning naming the agent.

`confirm` tools pause the run through agno's `requires_confirmation`, the same pause `run_write_tool` uses.

## Storage

Table `ixora.toolkits` (`db/tables.py`). `name` is unique per scope through two partial indexes: `toolkits_instance_name_key` on `name` for instance rows, `toolkits_personal_name_key` on `(owner_id, name)` for personal rows. `owner_id` is the personal toolkit's owner, or the admin who added an instance toolkit.

Earlier builds had a `shared` flag and one name per instance. Boot (`db.tables.ensure_ixora_tables`) moves such a table to scopes: a shared toolkit becomes an instance toolkit (its adder stays in `owner_id`), every other one its owner's personal toolkit. It then drops `shared` and the old unique constraint `toolkits_name_key`. Nothing is deleted, and a second run changes nothing.
