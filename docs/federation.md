# Multiple systems and instances

Ixora has two built ways to work across several IBM i systems or AgentOS instances, plus an opt-in A2A interface. A federation gateway is not built.

| Approach | What it gives you | Status |
|---|---|---|
| [Connections on one instance](#several-systems-on-one-instance) | One AgentOS reaches several IBM i systems through stored connections | Built |
| [Several stack instances](#several-stack-instances) | Separate AgentOS instances on one host, each with its own data, users, and connections | Built |
| [A2A interface](#a2a-interface) | Inbound calls from other agent frameworks | Built, off by default |
| [Fleet gateway](#fleet-gateway-not-built) | One endpoint in front of several instances | Not built |

## Several systems on one instance

A stored connection is one IBM i user profile on one system. An instance can hold connections to any number of systems.

1. Add a connection per system:

   ```bash
   ixora connections add --host <ibmi-host> --user <USER>
   ```

2. Bind each agent's profile slots to the connections it should use:

   ```bash
   ixora agents bind <agent-id> <slot>=<connection> <slot>=<connection>
   ```

Every IBM i tool call runs on the connection bound to the calling agent's slot, so two agents in one team can work on two systems. Without a binding, a call runs on the caller's default connection (`ixora connections default`) when the agent is built-in or the caller applied it. Scheduled runs use bindings only. The rules are in [agents/tools/ibmi/README.md](../agents/tools/ibmi/README.md#which-connection-a-call-runs-on) and [agent-runtime/](agent-runtime/).

## Several stack instances

`ixora stack install` creates one stack instance, `default`. `ixora stack add` adds another to the same stack. A stack instance is a separate API container; it is not one of the instances `app.multi_main` mounts in one process ([instances.md](instances.md)).

```bash
ixora stack add --id prod --name 'Production'
ixora --instance prod connections add --host <ibmi-host> --user <USER>
```

Each stack instance gets:

- its own API container, `api-<id>`, on the next API port: 18000, 18001, and so on;
- its own database, `ai_<id>`, in the shared `agentos-db` container (set `IXORA_DB_ISOLATION=shared` for one shared `ai` database: the instances then share one Company and one durable run queue table, and each instance's queue worker claims only the background runs submitted to that instance);
- its own `/data` volume (one shared volume under `IXORA_DB_ISOLATION=shared`);
- its own vault key, `~/.ixora/secrets/<id>.vault.key` (one `shared.vault.key` under `IXORA_DB_ISOLATION=shared`);
- its own bootstrap `admin` sign-in key, `SYSTEM_<ID>_AGENTOS_KEY` in `~/.ixora/.env` (mode 0600). The container sees only its SHA-256.

A new instance has no IBM i connection until you add one. The CLI stores no IBM i credentials: each instance keeps its passwords in its own vault.

| Command | Effect |
|---|---|
| `ixora stack list` | List stack instances (`ixora instances` lists every kind) |
| `ixora stack remove <id>` | Remove a stack instance and regenerate the compose file; `ixora stack restart` applies it. The instance's database and vault key file are kept. |
| `ixora stack packs select <id>` | Choose the packs an instance deploys (`~/.ixora/profiles/<id>.yaml`) |
| `ixora stack restart` | Regenerate `~/.ixora/docker-compose.yml` and restart the stack |
| `ixora --instance <id> ui` | Open the web UI (`http://localhost:13000`) signed in to that instance |

`~/.ixora/ixora-systems.yaml` lists the instances: id, display name, and kind. It holds no secrets.

Limits:

- Ports are positional. An instance's port is `IXORA_API_PORT` (default 18000) plus its position among stack instances, so removing one shifts the ports of the ones after it. Do not hard-code these ports in a load balancer.
- The `default` id belongs to the instance `ixora stack install` creates.

### Component ids per instance

The stack sets two variables on each `api-<id>` container, and code-defined agents, teams, and workflows add them to their id and name:

| Variable | Value | Effect |
|---|---|---|
| `IXORA_SYSTEM_ID` | The instance id | Appended to the component id: `ibmi-agent--prod` |
| `IXORA_SYSTEM_NAME` | The instance display name | Appended to the display name: `IBM i Agent (Production)` |

The helpers are `system_agent_id()` and `system_agent_name()` in `agents/config.py`. Without the variables (plain `docker compose`, the dev sandbox) components keep their base ids. Agents applied from a manifest keep the id their manifest names.

The `ibmi-core` pack ships `ibmi-agent`, `ibmi-security-agent`, `ibmi-sysadmin-agent`, `ibmi-knowledge-agent`, and the team `ibmi-team`. On a default install their ids end in `--default`.

## A2A interface

Set `A2A_INTERFACE=true` to serve Agno's A2A (Agent-to-Agent) routes, for inbound calls from other frameworks such as Google ADK or LangGraph. Under `app.multi_main:app`, set `a2a_interface: true` on the instance in `app/config/instances.yaml` instead ([instances.md](instances.md)).

The routes, for agents (and the same under `/a2a/teams/{id}` and `/a2a/workflows/{id}`):

- `GET /a2a/agents/{id}/.well-known/agent-card.json`: agent card
- `POST /a2a/agents/{id}`: the A2A JSON-RPC endpoint. Every A2A method goes here: `SendMessage`, `SendStreamingMessage`, `GetTask`, `CancelTask` and the rest, plus the v0.3 names (`message/send`, `tasks/get`, ...).

A request without an `A2A-Version` header is treated as A2A v0.3. A raw JSON-RPC caller that uses the v1 method names must send `A2A-Version: 1.0`; without it, the call returns HTTP 200 with JSON-RPC error `-32009` (`VERSION_NOT_SUPPORTED`). The v0.3 names work without the header. The a2a-sdk client sends the header itself.

Under `IXORA_AUTH=token` every A2A call needs a credential. agno checks the scope inside the route, per A2A method, on the agent, team or workflow the route names:

- `agents:run`, `teams:run` or `workflows:run` to send a message, cancel a task, or call any other method that is not a read;
- the matching `:read` scope for `GetTask`, `ListTasks`, `SubscribeToTask` and the push-notification config reads;
- either one for the agent card.

Members hold read and run on agents, teams and workflows, so they can use A2A on an instance that serves it ([auth/README.md](../auth/README.md#principals-roles-and-scopes)).

## Fleet gateway (not built)

A proposed gateway AgentOS would sit in front of several instances and offer:

- one endpoint for every instance;
- each instance's agents behind `RemoteAgent` proxies, namespaced `{agent_id}--{system_id}`;
- coordinator teams that fan a question out across instances and merge the answers.

It would use Agno's `agentos` remote protocol, which keeps sessions, streaming, and knowledge filters; A2A drops them. None of this exists in the repo. For several systems today, use connections on one instance or several stack instances.
