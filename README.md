<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/ixora-ai/assets/main/ixora-banner-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/ixora-ai/assets/main/ixora-banner-light.svg">
    <img src="https://raw.githubusercontent.com/ixora-ai/assets/main/ixora-banner-light.svg" alt="ixora: a multi-agent runtime for IBM i" width="100%">
  </picture>
</p>

Ixora is a multi-agent runtime for IBM i, built on [Agno AgentOS](https://docs.agno.com/agent-os/introduction). Its agents query and manage an IBM i through Db2 for i, over [Mapepire](https://mapepire-ibmi.github.io/).

The Ixora runtime is three services: the Agent API, the web UI and Postgres. Clients call the Agent API, and its agents reach the IBM i over Mapepire.

```mermaid
flowchart LR
    subgraph clients["Clients"]
        cli["ixora CLI"]
        mcp["MCP clients"]
        apps["Your apps"]
    end

    subgraph runtime["Ixora runtime"]
        api["Agent API"]
        agents["Agents and teams"]
        db[("Postgres<br/>Sessions, traces, memory, knowledge")]
        ui["Web UI<br/>Chat in the browser"]
    end

    ibmi["IBM i<br/>SQL and CL commands"]

    cli --> api
    mcp --> api
    apps --> api
    api --> agents
    api --> db
    api --- ui
    agents -- Mapepire --> ibmi
```

## Quickstart

Run a released version of Ixora on your machine with Docker or Podman. At the end you have a running instance and an agent that answers a question about your IBM i.

### What you need

- Docker, or Podman with the `docker-compose` binary as its compose provider ([Podman setup](docs/docker-guide.md#podman))
- The GitHub CLI (`gh`), to download the release files
- Node.js 22 or later, to install the `ixora` CLI
- An [Anthropic API key](https://console.anthropic.com/settings/keys)
- An IBM i with the Mapepire server running (default port 8076), and a user profile to sign on with

With Podman, replace `docker` with `podman` in each command below.

### Steps

1. Install the `ixora` CLI and check it:

   ```bash
   npm install -g @ibm/ixora
   ixora --version
   ```

2. Download the `compose.yaml` and `example.env` of a release into a new folder, and create `.env`. Replace `<tag>` with a release tag:

   ```bash
   mkdir -p ~/ixora && cd ~/ixora
   gh release download <tag> -R ixora-ai/ixora -p compose.yaml -p example.env
   cp example.env .env
   ```

3. Edit `.env`. Set `DB_PASS` to a password for the instance's Postgres. Compose does not start without one.

4. Start the instance. The command returns when the API is healthy:

   ```bash
   docker compose up -d
   ```

5. Invite yourself as the first admin, then register the instance with the CLI:

   ```bash
   docker compose exec api python -m auth invite admin --role admin
   ixora instances add --id local --agentos-url http://127.0.0.1:18000 --invite
   ```

   The first command prints an invite code. The second command prompts for it.

6. Add a model provider. The command prompts for the API key:

   ```bash
   ixora models providers add anthropic
   ```

7. Store an IBM i connection. Replace the host and user with your own:

   ```bash
   ixora connections add --host acmedev.example.com --user DEVUSER
   ```

8. Run an agent:

   ```bash
   ixora agents run ibmi-agent 'What tables are in ACMEDEV?'
   ```

   The agent answers with a list of tables from your IBM i.

9. Open the web UI, already signed in:

   ```bash
   ixora ui
   ```

   The UI is at <http://localhost:13000>.

The instance listens on `127.0.0.1` only. To change a port, set `IXORA_API_PORT`, `IXORA_UI_PORT` or `IXORA_DB_PORT` in `.env`. Settings, volumes and upgrades are in [docs/config.md](docs/config.md#release-compose). To move from the 0.x preview, follow [docs/release-notes/v1.md](docs/release-notes/v1.md).

## Build from source

For development, build and run the instance from a checkout. The `compose.yaml` in the repo builds the images and mounts the source. Its services are named `agentos-db`, `agentos-api` and `carbon-ui`. Install the `ixora` CLI first, as in step 1 of the [Quickstart](#quickstart).

1. Clone the repo and create `.env`:

   ```bash
   git clone https://github.com/ixora-ai/ixora.git && cd ixora
   cp example.env .env
   ```

2. Edit `.env`. Set `DB_PASS` to a password for the instance's Postgres.

3. Build and start the instance, then check the API:

   ```bash
   docker compose up -d
   curl http://localhost:8000/health
   ```

4. Invite yourself as the first admin, then register the instance with the CLI:

   ```bash
   docker compose exec agentos-api python -m auth invite admin --role admin
   ixora instances add --id local --agentos-url http://localhost:8000 --invite
   ```

5. Continue with steps 6 to 8 of the [Quickstart](#quickstart).

6. Open the web UI, already signed in:

   ```bash
   ixora ui --ui-url http://localhost:3000
   ```

The source build uses ports 8000 for the API, 3000 for the UI and 5432 for Postgres.

After a Python edit, run `docker compose restart agentos-api`. Developer setup, tests, and how to add agents and tools are in [CONTRIBUTING.md](CONTRIBUTING.md).

## Documentation

| Topic | Doc |
|---|---|
| All platform docs | [docs/README.md](docs/README.md) |
| Services and how they connect | [docs/architecture.md](docs/architecture.md) |
| Built-in agents and teams | [docs/agents.md](docs/agents.md), [docs/teams.md](docs/teams.md) |
| Define an agent in YAML | [docs/agent-builder.md](docs/agent-builder.md) |
| Settings | [docs/config.md](docs/config.md) |
| Sign-in and service accounts | [docs/auth/README.md](docs/auth/README.md) |
| IBM i connections | [docs/agent-runtime/README.md](docs/agent-runtime/README.md) |
| Docker and Podman | [docs/docker-guide.md](docs/docker-guide.md) |

## License

Apache License 2.0. See [LICENSE](LICENSE).
