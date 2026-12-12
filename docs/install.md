# Other ways to install Ixora

The [README](../README.md#quick-start) installs Ixora with the install script. This page covers the two other ways to install a released version: letting a coding agent run the install, and running each step by hand. All three end with the same result, a running instance in `~/ixora` and the `ixora` CLI signed in as admin. To build Ixora from the code instead, follow [CONTRIBUTING.md](../CONTRIBUTING.md#run-the-local-stack).

The install script's flags, prerelease installs, upgrades and removal are in [config.md → Install script](config.md#install-script).

## With a coding agent

Paste this prompt into a coding agent, such as Claude Code, IBM Bob or Cursor:

```text
Set up Ixora on this machine. Download
https://github.com/ixora-ai/ixora/releases/latest/download/setup.md
with curl, read the whole file, and follow it exactly.
```

The agent follows [`deploy/setup.md`](../deploy/setup.md). It installs the CLI, downloads the latest stable release into `~/ixora` and starts the instance. It then gives you the commands that create the admin user and sign the CLI in, and you type the admin password yourself, so the agent never sees it.

## By hand

The install script runs these steps for you. Besides Docker or Podman and Node.js 22, you need the GitHub CLI (`gh`) to download the release files. If you use Podman, replace `docker` with `podman` in each command.

1. Install the `ixora` CLI and check it:

   ```bash
   npm install -g @ibm/ixora
   ixora -V
   ```

2. Download the `compose.yaml` and `example.env` of a release into a new folder, and create `.env`. Replace `<tag>` with a tag from the [releases page](https://github.com/ixora-ai/ixora/releases):

   ```bash
   mkdir -p ~/ixora && cd ~/ixora
   gh release download <tag> -R ixora-ai/ixora -p compose.yaml -p example.env
   cp example.env .env
   ```

3. Edit `.env` and set `DB_PASS` to a password for the instance's Postgres. Compose does not start without one.

4. Start the instance. The command returns when the API is healthy:

   ```bash
   docker compose up -d
   ```

5. Invite yourself as the first admin, then register the instance with the CLI. The first command prints an invite code, and the second command prompts for it:

   ```bash
   docker compose exec api python -m auth invite admin --role admin
   ixora instances add --id local --agentos-url http://127.0.0.1:18000 --invite
   ```

Then continue with step 2 of the [Quick start](../README.md#quick-start).

The instance listens on `127.0.0.1` only. The API uses port 18000, the web UI 13000 and Postgres 15432. To change a port, set `IXORA_API_PORT`, `IXORA_UI_PORT` or `IXORA_DB_PORT` in `.env`. Settings, volumes and upgrades are in [config.md → Release compose](config.md#release-compose). To move from the 0.x preview, follow [release-notes/v1.md](release-notes/v1.md).
