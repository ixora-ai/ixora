# Set up Ixora

Instructions for a coding agent. The goal is a running local Ixora instance and the `ixora` CLI installed on this machine. Then stop and hand over to the user.

Run the steps in order. If a step fails, show its output to the user and stop.

## Rules

- Do not use `sudo`. Do not install Docker, Podman or Node.js.
- Do not print or read `.env`. It holds the database password.
- Do not send a request to a local port to check the instance. `compose up --wait` and `compose ps` are the only readiness checks.
- Do not ask the user for a password or an API key, and do not create the admin user. The user does that in step 6.

## 1. Check the machine

```bash
docker compose version && docker info
node --version
```

With Podman, use `podman` in place of `docker` in every command of this file.

Stop and tell the user what to install if no container tool runs, or if Node.js is older than 22. Docker Desktop and Podman Desktop both work.

## 2. Install the CLI

```bash
npm install -g '@ibm/ixora@1.0.0-0 - 1'
ixora --cli-version
```

The version must be 1.0.0 or later.

## 3. Download the release

```bash
mkdir -p ~/ixora && cd ~/ixora
```

Check the folder before you download:

- If `~/ixora/.env` exists, Ixora is already installed here. Keep the files and go to step 5.
- If there is no `.env` but `docker volume ls` lists `ixora_db-data`, stop. An earlier install left a database that a new password cannot open. Tell the user.

Download the files of the latest stable release and check them:

```bash
base=https://github.com/ixora-ai/ixora/releases/latest/download
curl -fsSL -O "$base/compose.yaml" -O "$base/example.env" -O "$base/SHA256SUMS"
grep -E ' (compose.yaml|example.env)$' SHA256SUMS | shasum -a 256 -c
```

Both files must report `OK`. On Linux without `shasum`, use `sha256sum -c`.

If the user named a release tag, set `base` to `https://github.com/ixora-ai/ixora/releases/download/<tag>`.

## 4. Write the settings

This command creates `.env` with a random database password and prints nothing:

```bash
(umask 077; sed "s/^DB_PASS=$/DB_PASS=$(openssl rand -hex 24)/" example.env > .env)
```

## 5. Start the instance

```bash
docker compose pull
docker compose up -d --wait
docker compose ps
```

`up -d --wait` returns when the API is healthy. The first pull can take several minutes.

The instance uses ports 18000 (API), 13000 (web UI) and 15432 (Postgres). If compose reports that a port is in use, tell the user which one. With their agreement, add `IXORA_API_PORT`, `IXORA_UI_PORT` or `IXORA_DB_PORT` with a free port to `.env`, and run `docker compose up -d --wait` again.

If the API is not healthy, show the output of `docker compose logs --tail 50 api` and stop.

## 6. Hand over

Stop here. Tell the user that the instance runs at `http://127.0.0.1:18000`, and give them these commands to run in their own terminal, in this order. Do not run them for the user.

Create the admin and sign the CLI in. The first command prints an invite code. The second asks for the code and for a new admin password of at least 12 characters:

```bash
cd ~/ixora
docker compose exec api python -m auth invite admin --role admin
ixora instances add --id local --agentos-url http://127.0.0.1:18000 --invite
```

Add a model provider and a database connection. Each command asks for its key or password. `--type` is `ibmi`, `postgres`, `mysql`, `sqlite` or another Toolbox type, and `ixora connections add --help` lists the other options:

```bash
ixora models providers add anthropic
ixora connections add <name> --type <type> --host <host> --user <user>
```

Recommend this command too. It installs the Ixora skills for coding agents (`use-ixora` and `build-ixora-agent`), so a coding agent can run and build Ixora agents. Run it in the project folder where the user works with their coding agent, or add `--global` for every project:

```bash
ixora skills install
```

Open the web UI, already signed in:

```bash
ixora ui
```

If the user changed the API port in step 5, use that port in the address above.
