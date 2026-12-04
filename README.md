<p align="center">
  <a href="https://ixora-docs.mintlify.app/home/what-is-ixora">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/ixora-ai/assets/main/ixora-banner-dark.svg">
      <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/ixora-ai/assets/main/ixora-banner-light.svg">
      <img src="https://raw.githubusercontent.com/ixora-ai/assets/main/ixora-banner-light.svg" alt="ixora: a multi-agent runtime for IBM i" width="100%">
    </picture>
  </a>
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

Run a released version of Ixora on your machine. At the end you have a running instance and an agent that answers a question about your IBM i.

### What you need

- **Docker Desktop or Podman Desktop**, installed and running. On Linux, Docker Engine with the compose plugin also works, and so does Podman with the `docker-compose` binary ([Podman setup](docs/docker-guide.md#podman)). The install script does not install either one.
- **Node.js 22 or later**, for the `ixora` CLI. Without it, the install script starts the instance and tells you how to add the CLI.
- An [Anthropic API key](https://console.anthropic.com/settings/keys)
- An IBM i with the Mapepire server running (default port 8076), and a user profile to sign on with

### Install

There are three ways to install. Each one ends with a running instance and the `ixora` CLI. To build Ixora from the code instead, see [Build from source](#build-from-source).

#### Option 1: with a coding agent (recommended)

Paste this prompt into a coding agent, such as Claude Code, IBM Bob or Cursor:

```text
Set up Ixora on this machine. Download
https://github.com/ixora-ai/ixora/releases/latest/download/setup.md
with curl, read the whole file, and follow it exactly.
```

The agent follows [`deploy/setup.md`](deploy/setup.md): it installs the CLI, downloads the latest stable release into `~/ixora` and starts the instance. It then gives you the commands that create the admin user and sign the CLI in. You type the admin password yourself, and the agent never sees it.

#### Option 2: with the install script

The script installs the latest stable release.

macOS and Linux:

```bash
curl -fsSL https://github.com/ixora-ai/ixora/releases/latest/download/install.sh | sh
```

Windows (PowerShell):

```powershell
irm https://github.com/ixora-ai/ixora/releases/latest/download/install.ps1 | iex
```

To install another release, such as a prerelease, name its tag from the [releases page](https://github.com/ixora-ai/ixora/releases):

```bash
curl -fsSL https://github.com/ixora-ai/ixora/releases/download/<tag>/install.sh | sh -s -- --version <tag>
```

```powershell
$env:IXORA_VERSION = '<tag>'; irm https://github.com/ixora-ai/ixora/releases/download/<tag>/install.ps1 | iex
```

The script asks for one thing: a password for the admin user, of at least 12 characters. It does the rest:

- checks the container tool and that ports 18000, 13000 and 15432 are free
- installs the `ixora` CLI with npm
- downloads the release's `compose.yaml` and `example.env` into `~/ixora` and checks them against the release checksums
- writes `.env` with a random database password
- starts the instance and waits until it is healthy
- creates the admin user and signs the CLI in

Run the script again at any time: it keeps `.env` and your data. The same script upgrades (`--upgrade`) and removes (`--uninstall`) the instance. Its flags are in [docs/config.md](docs/config.md#install-script).

#### Option 3: by hand

Run each step yourself with [Manual setup](#manual-setup).

### First steps

After any of the three installs:

1. Add a model provider. The command prompts for the API key:

   ```bash
   ixora models providers add anthropic
   ```

2. Store an IBM i connection. Replace the host and user with your own:

   ```bash
   ixora connections add --host acmedev.example.com --user DEVUSER
   ```

3. Run an agent:

   ```bash
   ixora agents run ibmi-agent 'What tables are in ACMEDEV?'
   ```

   The agent answers with a list of tables from your IBM i.

4. Open the web UI, already signed in:

   ```bash
   ixora ui
   ```

   The UI is at <http://localhost:13000>.

### Manual setup

The install script runs these steps for you. Use them when you want to run each one yourself. You also need the GitHub CLI (`gh`) to download the release files. With Podman, replace `docker` with `podman` in each command.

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

Then continue with [First steps](#first-steps).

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
