# Docker guide

Run Ixora from this repo with Docker or Podman, building the images from source. To run released images without a checkout, use the release compose file instead ([config.md → Release compose](config.md#release-compose)).

## Prerequisites

- Docker Desktop, or Podman with the `docker-compose` binary (see [Podman](#podman)).
- An Anthropic API key.
- An IBM i with the Mapepire server running (default port 8076), plus a host name, user profile and password.
- The `ixora` CLI, to register the stack and store IBM i connections.

## Quick start

1. Clone the repo and create `.env`:

   ```bash
   git clone https://github.com/ixora-ai/ixora.git && cd ixora
   cp example.env .env
   ```

2. Edit `.env`. Set `DB_PASS` to a password of your choice for the stack's Postgres (compose refuses to start without one).

3. Start the stack and wait for it (30 to 60 seconds on the first build):

   ```bash
   docker compose up -d
   docker compose ps
   curl http://localhost:8000/health
   ```

4. Invite yourself as the first admin, redeem the code with the CLI, add a model provider (its key is sealed in the vault; add `openai` too for knowledge embeddings, or set another [embedding model](config.md#embedding-model)), and store a connection. An agent runs on it once its manifest names it, or once you apply the agent with `--connection <source>=<name>`:

   ```bash
   docker compose exec agentos-api python -m auth invite admin --role admin
   ixora instances add --id local --agentos-url http://localhost:8000 --invite <code>
   ixora models providers add anthropic   # prompts for the key
   ixora connections add acmedev --type ibmi --host db.example.com --user DEVUSER
   ```

5. Open the web UI signed in with `ixora ui --ui-url http://localhost:3000`. The repo's stack serves the UI on port 3000; `ixora ui` alone opens the release compose file's port, 13000.

No IBM i credentials or model provider keys go in `.env`. The API reaches the IBM i directly, on stored connections, and models read their keys from stored providers.

### What runs

The database and API ports are published on `127.0.0.1` only. Write access to the database is admin access, so keep it that way.

| Service | Port | Purpose |
|---|---|---|
| `agentos-db` | 5432 | Postgres + pgvector |
| `agentos-api` | 8000 | AgentOS API. Runs every IBM i tool call in-process over Mapepire |
| `carbon-ui` | 3000 | Chat UI |

### Check it

```bash
docker compose ps                                                  # all three Up; agentos-api healthy
curl http://localhost:8000/health                                  # {"status":"ok",...}
curl -s -o /dev/null -w "%{http_code}" http://localhost:3000       # 200
```

### Stop and clean up

```bash
docker compose down      # stop; keeps data
docker compose down -v   # stop and delete all data: the database and the agentos-data volume
```

The vault key file lives in the `agentos-data` volume. Never delete that volume on its own: the database's stored passwords cannot be decrypted without it.

## Environment variables

`.env` is copied from `example.env`, which lists every setting. For local work you usually set:

| Variable | Default | Purpose |
|---|---|---|
| `DB_PASS` | none (required) | Password of the stack's Postgres. Outside `RUNTIME_ENV=dev` the API refuses the old default `ai` |
| `IXORA_PUBLISH_ADDRESS` | `127.0.0.1` | Address compose publishes the API and UI on. `0.0.0.0` exposes them to the LAN over plain HTTP |
| `IXORA_AUTH` | `token` | `none` runs every request as the built-in admin `local`: only with `RUNTIME_ENV=dev`, and only for requests from this machine |
| `IXORA_AGENT_MODEL` | `anthropic:claude-sonnet-4-6` | Base model; team members and leaders inherit it |
| `PARALLEL_API_KEY` | none | Raises the rate limit of the `query_web` sub-agent |

`DB_USER` and `DB_DATABASE` default to `ai`. `AGNO_DEBUG=true` in `.env` turns on agno's debug log, which prints every prompt, tool call and result: never use it with real data. Every variable, and model selection: [config.md](config.md).

Model provider keys are not environment variables here: `ixora models providers add <provider>` seals each in the vault. A key set in `.env` (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, ...) makes an environment provider instead, held in plain text and changed only by a restart ([config.md](config.md#model-providers)).

After you change `.env`, run `docker compose up -d agentos-api`. `docker compose restart` keeps the old environment.

## Compose profiles

`docker compose up -d` starts the three core services. The `rag` profile adds:

| Profile | Services | Ports | Purpose |
|---|---|---|---|
| `rag` | `opensearch`, `opensearch-init`, `rag-api` | 9200, 9600, 8003 (on `127.0.0.1`) | IBM i documentation retrieval API |

```bash
docker compose --profile rag up -d
```

## Auth

`IXORA_AUTH=token` (the default) needs a credential on every request except the [public paths](auth/reference.md#public-paths).

1. Invite the first admin inside the API container. It prints a one-time code:

   ```bash
   docker compose exec agentos-api python -m auth invite admin --role admin
   ```

2. Redeem the code from your workstation. The CLI asks for a new password and stores a sign-in key:

   ```bash
   ixora instances add --id local --agentos-url http://localhost:8000 --invite <code>
   ixora -i local whoami
   ```

3. Check that a request without a credential is refused (401):

   ```bash
   curl http://localhost:8000/auth/me
   ```

Run the same `invite` command again for an existing user to recover from a lockout: it issues a fresh code. An admin invites others with `ixora users invite <name>`. Any person mints service accounts with `ixora sa create`. Details: [docs/auth/operations.md](auth/operations.md#get-the-first-admin) and [auth/README.md](../auth/README.md).

`IXORA_AUTH=none` (every request runs as the built-in admin `local`, no credential) is not for everyday work: use the invite flow above. It boots only with `RUNTIME_ENV=dev` and serves only the local machine: a request whose `Host` is not `localhost`, `127.0.0.1` or `[::1]`, or whose `Origin` is not a page on one of those hosts, is refused (`403 loopback_only`). See [auth/README.md](../auth/README.md#modes).

The vault key file is generated on first boot at `/data/ixora-vault.key`, in the `agentos-data` volume. Back it up; see [vault.md](agent-runtime/vault.md).

## RAG profile

The `rag` profile runs OpenSearch with a snapshot of IBM i documentation and a retrieval API on port 8003. No built-in agent calls it today.

1. Download the knowledge-base snapshot (about 917 MB, to `artifacts/index/`) and the embedding model (about 90 MB, to `artifacts/models/`):

   ```bash
   ./scripts/download-kb.sh
   ./scripts/download-models.sh
   ```

2. Start the profile and watch `opensearch-init` restore the index. Wait for it to exit successfully:

   ```bash
   docker compose --profile rag up -d
   docker compose logs -f opensearch-init
   ```

3. Check the API:

   ```bash
   curl http://localhost:8003/health
   curl -X POST http://localhost:8003/retrieve \
     -H "Content-Type: application/json" \
     -d '{"query": "What is a job queue?", "top_k": 3}'
   ```

| Problem | Fix |
|---|---|
| `opensearch` unhealthy | It needs at least 2 GB of memory. Raise the Docker Desktop or Podman machine memory |
| `rag-api` cannot reach OpenSearch | OpenSearch was not ready. Run `docker compose restart rag-api` |
| Snapshot not found | Run `./scripts/download-kb.sh` |
| Embedding model not found | Run `./scripts/download-models.sh` |

## Local development

Compose mounts the repo into the API container, so the container runs your working tree. Restart it to pick up Python edits; no rebuild is needed.

```bash
docker compose logs -f agentos-api                                   # watch the API log
docker compose restart agentos-api                                   # pick up Python edits
docker compose up -d agentos-api                                     # apply a changed .env
docker compose build agentos-api && docker compose up -d agentos-api # after a Dockerfile or requirements change
```

### Hot reload (opt-in)

Set `UVICORN_RELOAD=1` in `.env`, then run `docker compose up -d agentos-api`. uvicorn restarts the worker on each Python edit.

It is off by default. uvicorn's reload supervisor does not watch its worker. If the worker dies (for example, an OOM kill), the supervisor keeps port 8000 open with nothing behind it: every request hangs, including `/health`, and `restart: unless-stopped` never fires. `docker ps` then shows `agentos-api` as `(unhealthy)`; `docker compose restart agentos-api` recovers it. Without reload, a dead worker exits the container and compose restarts it.

With reload on, compose also sets `WATCHFILES_FORCE_POLLING=true`. On a Podman machine the bind mount sends no file events, so the default watcher never fires (#271); polling picks up an edit in about a second. Polling checks every file under `/app`, including a `.venv` or `carbon-ui/node_modules` in the checkout: about half a CPU core while idle for a 30,000-file tree. Raise `WATCHFILES_POLL_DELAY_MS` (default `300`) to lower the cost. On Docker Desktop, set `WATCHFILES_FORCE_POLLING=false` to keep event-based watching.

### Frontend

The `carbon-ui` service builds from `carbon-ui/Dockerfile`. For faster iteration, run the UI on the host. `IXORA_API_PORT` sets the API port a new browser starts on (default 18000, the release compose file's):

```bash
cd carbon-ui && pnpm install && IXORA_API_PORT=8000 pnpm dev   # dev server on :3001
```

### Local agent runner

`cli.py` runs a code agent in a terminal, without the UI:

```bash
uv run python cli.py --list
uv run python cli.py --agent security
uv run python cli.py --agent assistant --prompt 'What tables are in ACMEDEV?'
```

It runs the IBM i team's members on the host, so its IBM i calls run on source `system` of the applied `ibmi-agent`, as every code component's do. It needs the stack's database (`DB_HOST=localhost`) and the vault key file (`IXORA_VAULT_KEY_FILE`).

## Platform setup

### macOS

```bash
brew install --cask docker
```

Start Docker Desktop and wait until it reports running. Then follow [Quick start](#quick-start).

### Linux (x86_64, aarch64)

Docker:

```bash
curl -fsSL https://get.docker.com | sh
sudo systemctl enable --now docker
```

Podman: see [Podman](#podman).

### Windows

Install [Docker Desktop for Windows](https://www.docker.com/products/docker-desktop/) with the WSL 2 backend. Open a WSL terminal and follow [Quick start](#quick-start).

### IBM Power (ppc64le)

Docker is not available on ppc64le. Use Podman with the `docker-compose` binary:

```bash
sudo dnf install podman
sudo curl -SL https://github.com/docker/compose/releases/latest/download/docker-compose-linux-ppc64le \
  -o /usr/local/bin/docker-compose
sudo chmod +x /usr/local/bin/docker-compose
systemctl --user enable --now podman.socket
```

The default database image (`agnohq/pgvector`) has no ppc64le build. Set this in `.env`, with the ixora release you run (the `latest` tag no longer moves):

```bash
IXORA_DB_IMAGE=ghcr.io/ixora-ai/ixora-db:v1.0.0
```

The `ghcr.io/ixora-ai/*` images are private, so pulling it needs registry authentication (see [GHCR image pull fails](#ghcr-image-pull-fails)). Then follow [Quick start](#quick-start) with `podman compose` in place of `docker compose`.

## Podman

Podman replaces Docker but needs the standalone `docker-compose` binary as its compose provider.

1. Install `docker-compose`.

   On macOS:

   ```bash
   brew install docker-compose
   podman compose version
   ```

   On Linux:

   ```bash
   ARCH=$(uname -m)  # x86_64, aarch64, or ppc64le
   sudo curl -SL "https://github.com/docker/compose/releases/latest/download/docker-compose-linux-${ARCH}" \
     -o /usr/local/bin/docker-compose
   sudo chmod +x /usr/local/bin/docker-compose
   podman compose version
   ```

   Do not use `podman-compose` (the Python reimplementation): it mishandles healthcheck-based start order.

2. On Linux, enable the Podman API socket:

   ```bash
   systemctl --user enable --now podman.socket
   ls /run/user/$(id -u)/podman/podman.sock
   ```

   On macOS, the Podman machine provides the socket. Start it with `podman machine start`.

3. Use `podman compose` wherever this guide says `docker compose`:

   ```bash
   podman compose up -d
   podman compose logs -f agentos-api
   ```

## Troubleshooting

### Services do not start

```bash
docker compose ps
docker compose logs agentos-api
```

### Print the container environment

The entrypoint can print the environment at boot. It is off by default because container logs reach more people than `.env`.

```bash
PRINT_ENV_ON_LOAD=true docker compose up -d agentos-api
docker compose logs agentos-api | head -80
```

Values of names containing `KEY`, `TOKEN`, `PASS`, `SECRET` or `URL` print as `********`. Turn it off again when you are done.

### Port already in use

```bash
lsof -i :8000   # or :3000, :5432
```

Stop the other process, or change the port in `compose.yaml`.

### API shows `unhealthy`

`docker ps` marks `agentos-api` `(unhealthy)` when `/health` stops answering. With `UVICORN_RELOAD=1`, the reload supervisor has outlived its worker (see [Hot reload](#hot-reload-opt-in)); run `docker compose restart agentos-api`. Otherwise, read `docker compose logs agentos-api` for the boot error.

### Boot stops at the vault

- `Vault key file … is missing but the vault holds … secret(s)`: restore the key file from backup. The API never generates a key while secrets exist.
- `… sealed with key(s) …, which vault key file … does not contain`: add the missing key as a later line of the file.
- `Cannot create vault key file …`: the path is not writable. Set `IXORA_VAULT_KEY_FILE` to a writable path.

See [vault.md](agent-runtime/vault.md).

### Agents fail on IBM i calls

IBM i tool calls run inside the API. The error code is in the tool envelope and in the API log:

```bash
docker compose logs agentos-api | grep -i mapepire
```

| Code | Fix |
|---|---|
| `RUNTIME_MAPEPIRE_UNREACHABLE` | Check the host and that Mapepire runs on the IBM i (default port 8076): `ixora connections check <name>`. A changed certificate needs `ixora connections update <name> --trust-new-certificate` |
| `RUNTIME_MAPEPIRE_AUTH_FAILED` | Store the new password: `ixora connections update <name>` |
| `RUNTIME_CONNECTION_UNAVAILABLE` | The source's connection is gone, its owner is disabled, or its password no longer decrypts (vault key missing, or the row was edited). For the IBM i team, no `ibmi-agent` is applied: apply it with `ixora agents apply examples/ibmi-agents/ibmi-agent --connection system=<name>`. Otherwise apply the agent again on another connection (`--connection <source>=<name>`), restore a missing key file, or remove the connection and add it again |
| `RUNTIME_MAPEPIRE_TIMEOUT` | Raise `MCP_TOOL_TIMEOUT_SECONDS` (default 30) |
| `RUNTIME_RESULT_TOO_LARGE` | Ask for less: fewer columns, or fewer rows (`WHERE`, `FETCH FIRST n ROWS ONLY`) |
| SQLSTATE 42505 or `PREFLIGHT_READ_ONLY_VIOLATION` | From `run_tool`: the YAML tool's statement is not one SELECT, WITH or VALUES. `run_tool` refuses it on every connection, so the agent's author must declare the tool `security.readOnly: false` (it then runs through the confirmation-gated `run_write_tool`). From any other tool: the connection's `access=read call` refused a write. Only if the connection should write: `ixora connections update <name> --option access=all` |

### Database connection

With `WAIT_FOR_DB=True` (set in `compose.yaml`), the API waits at boot until Postgres answers and logs `database not ready (...)` once a second. After 300 s it exits with `Timed out after 300s waiting for database at agentos-db:5432` and restarts. The database is then the problem:

```bash
docker compose logs agentos-db
docker compose exec agentos-db psql -U ai -d ai -c "SELECT 1"
```

### Rebuild from scratch

This deletes all data, including the vault key file:

```bash
docker compose down -v
docker compose build --no-cache
docker compose up -d
```

### Cannot connect to the Docker daemon

Start the engine:

- macOS: open Docker Desktop.
- Linux: `sudo systemctl start docker`.
- Podman: `systemctl --user start podman.socket`.

### GHCR image pull fails

An `unauthorized` or `denied` error on a `ghcr.io` pull means you need to log in. Use a GitHub token with the `read:packages` scope:

```bash
echo "$GITHUB_TOKEN" | docker login ghcr.io -u <github-user> --password-stdin
```

The `ghcr.io/ixora-ai/*` images (`ixora-api`, `ixora-ui`, `ixora-db`) are private, so anonymous pulls are refused.

## Quick reference

```bash
docker compose up -d                                                  # core stack
docker compose --profile rag up -d                                    # with the RAG API
docker compose exec agentos-api python -m auth invite admin --role admin   # first admin (token mode)
docker compose ps
docker compose logs -f agentos-api
docker compose restart agentos-api
docker compose down
```
