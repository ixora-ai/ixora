<p align="center">
  <a href="https://ixora-docs.mintlify.app/home/what-is-ixora">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/ixora-ai/assets/main/ixora-banner-dark.svg">
      <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/ixora-ai/assets/main/ixora-banner-light.svg">
      <img src="https://raw.githubusercontent.com/ixora-ai/assets/main/ixora-banner-light.svg" alt="ixora: an agent runtime for databases, including IBM i" width="100%">
    </picture>
  </a>
</p>

Ixora is an open source agent runtime for databases, including IBM i, that you run on your own machine or server. You give it a database connection and an agent, and the agent answers questions about that database by running SQL on it. Each agent is a short YAML file that names the databases it uses and the SQL tools it may run, and you create, run and manage agents with the `ixora` command-line tool. Ixora is built on [Agno AgentOS](https://docs.agno.com/agent-os/introduction), and besides IBM i it works with Postgres, MySQL, SQLite and other databases.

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

    dbs["Databases<br/>IBM i over Mapepire<br/>Postgres, MySQL, SQLite and others through MCP Toolbox"]

    cli --> api
    mcp --> api
    apps --> api
    api --> agents
    api --> db
    api --- ui
    agents -- SQL tools --> dbs
```

The `ixora` CLI, the web UI, MCP clients and your own apps all talk to the Agent API. The API runs your agents, and each agent reaches its databases through a connection you store on the instance.

## Quick start

This guide installs Ixora, connects it to one of your databases and gets a first answer from an agent. You need:

- Docker or Podman with compose, installed and running
- Node.js 22 or later, for the `ixora` CLI
- An [Anthropic API key](https://console.anthropic.com/settings/keys)
- A database the instance can reach and a read-only login for it, such as a Postgres or MySQL database, or an IBM i with the Mapepire server running

1. Install Ixora. The script installs the `ixora` CLI, starts the instance in `~/ixora` and signs the CLI in as admin. It asks you to choose an admin password of at least 12 characters:

   ```bash
   curl -fsSL https://github.com/ixora-ai/ixora/releases/latest/download/install.sh | sh
   ```

   On Windows, run this in PowerShell instead:

   ```powershell
   irm https://github.com/ixora-ai/ixora/releases/latest/download/install.ps1 | iex
   ```

2. Add Anthropic as the model provider. The command prompts for your API key:

   ```bash
   ixora models providers add anthropic
   ```

3. Store a connection to your database. Replace the host, database and login with your own. The command prompts for the password. Because the instance runs in a container, it reaches a database on this machine at `host.docker.internal` (with Docker Desktop or a Podman machine) rather than at `localhost`:

   ```bash
   ixora connections add shop --type postgres --host db.example.com --port 5432 --database shop --user agent_ro
   ```

4. Create a starter agent. This writes a folder `my-agent` with an `agent.yaml` that has one database source, named `main`:

   ```bash
   ixora agents init my-agent --source-type postgres
   ```

5. Apply the agent to the instance, and run its `main` source on the `shop` connection. When the command asks `Lend it?`, answer `y` so that the agent can use your connection:

   ```bash
   ixora agents apply my-agent --connection main=shop
   ```

6. Ask the agent a question:

   ```bash
   ixora agents run my-agent 'Which tables are in the database?'
   ```

The agent answers with a list of the tables in your database.

For an IBM i, store the connection with `--type ibmi` and your user profile, for example `ixora connections add acmedev --type ibmi --host db.example.com --user DEVUSER`. The command shows the Mapepire server's certificate and asks you to trust it. Then use `--source-type ibmi` in step 4 and `--connection main=acmedev` in step 5. The IBM i starter reads the system's status, so in step 6 ask a question such as `'How many jobs are active on the system?'`.

To let a coding agent run the install, or to run each install step yourself, see [docs/install.md](docs/install.md).

## Use it

Chat with Ixora Assistant, the agent every instance starts with:

```bash
ixora chat
```

Open the web UI at <http://localhost:13000>, already signed in:

```bash
ixora ui
```

List the agents on the instance, and browse the database as your connection sees it:

```bash
ixora agents list
ixora explore --connection shop tables
```

To make the agent your own, edit its SQL tools in `my-agent/agent.yaml` and its instructions in `my-agent/instructions.md`, then run the apply command from step 5 again.

## Where to go next

- The [What is Ixora](https://ixora-docs.mintlify.app/home/what-is-ixora) page on the docs site gives an overview of Ixora.
- [docs/agent-builder.md](docs/agent-builder.md) explains how to write an agent manifest and its SQL tools.
- The [Ixora cookbook](https://github.com/ixora-ai/cookbook) has complete Postgres, MySQL, SQLite and team examples, and [ixora-ai/ibmi-examples](https://github.com/ixora-ai/ibmi-examples) has IBM i agents and a team.
- [docs/install.md](docs/install.md) covers installing with a coding agent or by hand, and [docs/config.md](docs/config.md#install-script) covers the install script's options, upgrades and removal.
- [docs/agent-runtime/README.md](docs/agent-runtime/README.md) explains connections and sources.
- [docs/docker-guide.md](docs/docker-guide.md#podman) covers Podman setup.
- [CONTRIBUTING.md](CONTRIBUTING.md) explains how to build and run Ixora from source.
- [docs/README.md](docs/README.md) lists every platform doc.

## License

Apache License 2.0. See [LICENSE](LICENSE).
