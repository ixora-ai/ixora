# ixora

A multi-agent platform for IBM i, built on [Agno AgentOS](https://docs.agno.com/agent-os/introduction). Agents reach Db2 for i directly over [Mapepire](https://mapepire-ibmi.github.io/).

[Agno docs](https://docs.agno.com) · [Discord](https://agno.com/discord) · [Mapepire](https://mapepire-ibmi.github.io/)

## Architecture

```text
carbon-ui (:3000) ──▶ agentos-api (:8000) ──Mapepire (:8076)──▶ IBM i
                          │
                          ▼
                   agentos-db (:5432)
                   Postgres + pgvector
```

The stack is three services. There is no MCP container: the API runs every IBM i tool call in-process, on a stored IBM i connection. See [docs/architecture.md](docs/architecture.md).

## What's included

- **4 agents**: IBM i Agent (generalist SQL and CL), Security Agent, Sys Admin Agent, and Knowledge Agent. See [docs/agents.md](docs/agents.md).
- **1 team** that routes a request to the right agent. See [docs/teams.md](docs/teams.md).
- **A learning system**: agents save what they discover about your IBM i and reuse it. See [docs/learning.md](docs/learning.md).
- **Sign-in and service accounts**: people sign in for short-lived access tokens; CI and products use service-account tokens. See [docs/auth/README.md](docs/auth/README.md); module reference in [auth/README.md](auth/README.md).
- **Stored IBM i connections**: each agent runs under an IBM i user profile stored on the instance. Passwords are encrypted in the vault. See [docs/agent-runtime/README.md](docs/agent-runtime/README.md).
- **Manifest agents**: define an agent in YAML, apply it with `ixora agents apply`, and roll back by version.

A security-assessment workflow is in `workflows/` but is not deployed by default.

## Quick start

Run a released version of Ixora with Docker or Podman, then drive it with the `ixora` CLI. Each release attaches a `compose.yaml` and an `example.env`; they start Postgres (`db`), the API (`api`) and the web UI (`ui`) from published images.

Prerequisites:

- Docker, or Podman with the `docker-compose` binary as its compose provider ([docs/docker-guide.md → Podman](docs/docker-guide.md#podman))
- The GitHub CLI (`gh`), to download the release files
- The `ixora` CLI: `npm install -g @ibm/ixora`
- An [Anthropic API key](https://console.anthropic.com/settings/keys)
- An IBM i with the Mapepire server running (default port 8076), and a user profile to sign on with

Steps:

1. Download a release's `compose.yaml` and `example.env` into a new folder, and create `.env`:

   ```bash
   mkdir -p ~/ixora && cd ~/ixora
   gh release download <tag> -R ixora-ai/ixora -p compose.yaml -p example.env
   cp example.env .env
   ```

2. Edit `.env`. Set `DB_PASS` to a password for the instance's Postgres (compose refuses to start without one).

3. Start the instance. The command returns when the API is healthy:

   ```bash
   docker compose up -d                    # or: podman compose up -d
   ```

4. Invite yourself as the first admin, then register the instance with the CLI and redeem the code:

   ```bash
   docker compose exec api python -m auth invite admin --role admin
   ixora instances add --id local --agentos-url http://127.0.0.1:18000 --invite
   ```

5. Add a model provider. The key is sealed in the vault; add `openai` too for knowledge embeddings:

   ```bash
   ixora models providers add anthropic   # prompts for the key
   ```

6. Store an IBM i connection. Your first connection becomes your default, and the built-in agents run on it:

   ```bash
   ixora connections add --host acmedev.example.com --user DEVUSER
   ```

7. Run an agent:

   ```bash
   ixora agents run ibmi-agent 'What tables are in ACMEDEV?'
   ```

8. Open the web UI signed in with `ixora ui`. The UI is at <http://localhost:13000>.

Settings, volumes and upgrades: [docs/config.md → Release compose](docs/config.md#release-compose). Coming from the 0.x preview: there is no in-place upgrade; follow [docs/release-notes/v1.md](docs/release-notes/v1.md).

## Run from source

For development, build and run the stack from a checkout. The repo's `compose.yaml` builds the images and mounts the source; its services are `agentos-db`, `agentos-api` and `carbon-ui`.

```bash
git clone https://github.com/ixora-ai/ixora.git && cd ixora
cp example.env .env                     # set DB_PASS
docker compose up -d
docker compose exec agentos-api python -m auth invite admin --role admin
ixora instances add --id local --agentos-url http://localhost:8000 --invite
```

Then continue with step 5 above. Details: [CONTRIBUTING.md](CONTRIBUTING.md#run-the-local-stack) and [docs/docker-guide.md](docs/docker-guide.md).

## Configuration

The repo's `example.env` lists every setting the API reads. The ones you set most often:

| Variable | Default | Purpose |
|---|---|---|
| `IXORA_AUTH` | `token` | `token`: every request needs a credential. `none`: local development only |
| `IXORA_VAULT_KEY_FILE` | `/data/ixora-vault.key` | Key file for stored passwords and instance secrets. Back it up |

IBM i host, user and password are never set in the environment. Store them with `ixora connections add`.

Model provider keys do not go in `.env`: add each provider with `ixora models providers add <provider>`, which seals its key in the vault and applies it with no restart. A key set in the environment instead makes an environment provider, held in plain text in `.env` and the container and changed only by a restart ([docs/config.md](docs/config.md#model-providers)).

Full reference: [docs/config.md](docs/config.md).

## Documentation

- [docs/README.md](docs/README.md): index of the platform docs
- [CONTRIBUTING.md](CONTRIBUTING.md): developer setup, testing, and adding agents, tools and teams
- [docs/docker-guide.md](docs/docker-guide.md): Docker and Podman setup, compose profiles, troubleshooting

## License

Apache License 2.0. See [LICENSE](LICENSE).
