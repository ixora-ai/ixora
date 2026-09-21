# Docker Guide

End-to-end instructions for running Ixora locally with Docker or Podman.

---

## Prerequisites

| Requirement | Notes |
|-------------|-------|
| **Docker Desktop** or **Podman** | macOS: `brew install --cask docker`. Linux: see [Platform Setup](#platform-setup). |
| **Compose provider** | Docker Desktop includes `docker compose`. Podman needs `docker-compose` standalone — see [Podman Setup](#podman). |
| **Anthropic API key** | Get one from [console.anthropic.com](https://console.anthropic.com/) |
| **IBM i system** | Hostname, user profile, and password. Mapepire must be enabled (default port 8076). |

---

## Quick Start

```bash
# 1. Clone the repo
git clone https://github.com/ibmi-agi/ixora.git && cd ixora

# 2. Create .env from the template
cp example.env .env

# 3. Edit .env — set these three required values:
#    ANTHROPIC_API_KEY=sk-ant-...
#    DB2i_HOST=your-ibmi-hostname
#    DB2i_USER=YOUR_USER
#    DB2i_PASS=YOUR_PASS

# 4. Start all core services
docker compose up -d

# 5. Wait for services to be ready (~30–60 seconds on first build)
docker compose ps

# 6. Verify the API is healthy
curl http://localhost:8000/health

# 7. Open the UI
open http://localhost:3000
```

In the UI, click the endpoint selector in the top bar, press `+`, enter `localhost:8000`, and select it.

### What's Running

After `docker compose up -d`, three services start:

| Service | Port | What it does |
|---------|------|-------------|
| `agentos-db` | 5432 | PostgreSQL + pgvector — sessions, memory, knowledge embeddings |
| `agentos-api` | 8000 | FastAPI backend — hosts agents, teams, and workflows, and runs every IBM i tool call in-process over Mapepire (port 8076 on your IBM i) |
| `carbon-ui` | 3000 | Browser UI — chat interface for interacting with agents |

There is no separate MCP container: the API talks to your IBM i directly with the `DB2i_*` values from `.env`.

### Verify Everything Works

```bash
# All three services should show "Up" or "healthy"
docker compose ps

# API should return {"status":"ok"} or similar
curl http://localhost:8000/health

# UI should be reachable
curl -s -o /dev/null -w "%{http_code}" http://localhost:3000
```

### Stop and Clean Up

```bash
# Stop all services (preserves data)
docker compose down

# Stop and remove all data (sessions, memory, knowledge)
docker compose down -v

# Rebuild images after code changes
docker compose build
docker compose up -d
```

---

## Environment Variables

The `.env` file controls all configuration. Copy `example.env` and edit it:

```bash
cp example.env .env
```

### Required

| Variable | Description |
|----------|-------------|
| `ANTHROPIC_API_KEY` | Anthropic API key for Claude models |
| `DB2i_HOST` | IBM i hostname or IP address |
| `DB2i_USER` | IBM i user profile |
| `DB2i_PASS` | IBM i password |

### Optional

| Variable | Default | Description |
|----------|---------|-------------|
| `DB2_PORT` | `8076` | Mapepire port on the IBM i |
| `DB2i_JDBC_OPTIONS` | `access=read call` | JDBC properties for every IBM i job; the default is the read-only floor. `access=all` opens writes (see [config.md](config.md#ibm-i-mapepire)). |
| `DB_USER` | `ai` | PostgreSQL user |
| `DB_PASS` | `ai` | PostgreSQL password |
| `DB_DATABASE` | `ai` | PostgreSQL database name |
| `PARALLEL_API_KEY` | — | Parallel.ai API key (raises rate limit for the `query_web` sub-agent; keyless fallback when unset) |
| `OPENAI_API_KEY` | — | OpenAI key (used for embeddings, and for agent chat if `IXORA_AGENT_MODEL` is `openai:*`) |
| `IXORA_AGENT_MODEL` | `anthropic:claude-sonnet-4-6` | Default model for all agents (format: `provider:model-name`) |
| `IXORA_TEAM_MODEL` | `anthropic:claude-haiku-4-5` | Default model for team members |
| `IXORA_MODEL_PROVIDER` | — | Set to `openai-compatible` to flag a self-hosted OpenAI-protocol endpoint (informational; the behaviour is gated by `IXORA_OPENAI_BASE_URL`) |
| `IXORA_OPENAI_BASE_URL` | — | Base URL of an OpenAI-compatible server (e.g., `http://host.docker.internal:8080/v1`). When set, `openai:*` models route here instead of `api.openai.com`. Embeddings are not affected. See [Model Configuration](architecture.md#model-configuration). |
| `CORS_ORIGINS` | `*` | Comma-separated allowed origins |
| `RAG_API_URL` | `http://localhost:8003` | RAG API endpoint (for CLI; Docker overrides internally) |
| `RAG_API_TIMEOUT` | `120` | RAG API request timeout in seconds |

Database defaults (`ai`/`ai`/`ai`) work out of the box with Docker Compose — no configuration needed unless you have an existing PostgreSQL instance.

---

## Compose Profiles

The base `docker compose up -d` starts the three core services. Profiles add optional capabilities:

| Profile | Services Added | Ports | Use Case |
|---------|---------------|-------|----------|
| `auth` | system-ui | 3001 | Admin dashboard for API keys and IBM i connections |
| `rag` | opensearch, opensearch-init, rag-api | 9200, 8003 | IBM i knowledge base retrieval |
| `multi` | agentos-api-multi | 8100 | Multi-instance API server |

### Start with a Profile

```bash
# Knowledge base (RAG)
docker compose --profile rag up -d

# Admin dashboard (requires auth — see next section)
docker compose -f compose.yaml -f compose.auth.yaml --profile auth up -d

# Combine profiles
docker compose -f compose.yaml -f compose.auth.yaml --profile auth --profile rag up -d
```

---

## Testing with Auth

By default, all API requests pass through without credentials. To enable API key authentication and per-user IBM i connections, layer the auth compose file:

### 1. Generate Auth Keys

```bash
# Interactive setup — generates the Fernet encryption key and master API key
uv run setup-auth
```

This writes `AUTH_ENCRYPTION_KEY` and `AUTH_MASTER_KEY` into your `.env`. No key files are created.

### 2. Start with Auth Enabled

```bash
docker compose -f compose.yaml -f compose.auth.yaml up -d
```

### 3. Create a Dev API Key

```bash
uv run apikeys create --name "dev"
# Save the ixr_... token from the output
```

### 4. Verify Auth Works

```bash
# Authenticated request — should return 200
curl -H "Authorization: Bearer ixr_YOUR_KEY" http://localhost:8000/health

# Unauthenticated request — should return 401
curl http://localhost:8000/health
```

### 5. (Optional) Admin Dashboard

```bash
docker compose -f compose.yaml -f compose.auth.yaml --profile auth up -d
```

Open `http://localhost:3001` to manage API keys and IBM i connections through a web interface.

### Auth Environment Variables

These are set automatically by `uv run setup-auth`. You should not need to edit them manually.

| Variable | Description |
|----------|-------------|
| `AUTH_ENABLED` | `true` when auth is active |
| `AUTH_MASTER_KEY` | Admin API key (`ixr_...` format) |
| `AUTH_ENCRYPTION_KEY` | Fernet key for encrypting stored credentials |
| `MCP_AUTH_MODE` | `ibmi` for per-user connections (the API opens each caller's registered connection per request), `none` for the shared `DB2i_*` credentials |

---

## Testing with RAG (Knowledge Base)

The RAG profile adds a curated IBM i knowledge base that agents can search for documentation context.

### 1. Download the Knowledge Base Snapshot

```bash
# Downloads ~917 MB archive to artifacts/index/
./scripts/download-kb.sh
```

### 2. Download the Embedding Model

```bash
# Downloads ~90 MB model to artifacts/models/
./scripts/download-models.sh
```

### 3. Start RAG Services

```bash
docker compose --profile rag up -d
```

On first startup, `opensearch-init` extracts the snapshot and restores the index. Watch its progress:

```bash
docker compose logs -f opensearch-init
```

Wait until you see the init container exit successfully, then verify:

```bash
# RAG API health check
curl http://localhost:8003/health

# Test retrieval
curl -X POST http://localhost:8003/retrieve \
  -H "Content-Type: application/json" \
  -d '{"query": "What is a job queue?", "top_k": 3}'
```

### 4. Test in the UI

Open `http://localhost:3000`, select the **IBM i Knowledge Agent**, and ask a question like "What is a data area?"

### RAG Troubleshooting

| Problem | Fix |
|---------|-----|
| `opensearch` unhealthy | Needs at least 2 GB RAM. On macOS, increase Docker Desktop memory in Settings > Resources. |
| `rag-api` can't connect to OpenSearch | OpenSearch wasn't ready before rag-api started. Run `docker compose restart rag-api`. |
| Snapshot not found | Run `./scripts/download-kb.sh` to download it. |
| Embedding model not found | Run `./scripts/download-models.sh` to download it. |

---

## Local Development

The default compose config mounts the project directory into the API container, so the container always runs your working tree — restart it to pick up Python edits, no rebuild needed:

```bash
# Start services
docker compose up -d

# Watch API logs while developing
docker compose logs -f agentos-api

# Pick up Python edits
docker compose restart agentos-api

# Apply a changed .env — restart reuses the container's environment; up -d recreates it
docker compose up -d agentos-api

# Rebuild the API image after changing Dockerfile or requirements
docker compose build agentos-api && docker compose up -d agentos-api
```

### Hot Reload (opt-in)

Set `UVICORN_RELOAD=1` in `.env` and `docker compose up -d agentos-api` to run uvicorn with `--reload`, so Python edits restart the worker automatically. It is off by default because uvicorn's reload supervisor does not watch its worker: if the worker dies (an OOM kill under memory pressure, say) the supervisor keeps port 8000 with nothing behind it, every request — including `/health` — hangs, and `restart: unless-stopped` never fires because the supervisor is still PID 1. The compose healthcheck flags this as `(unhealthy)` in `docker ps`; `docker compose restart agentos-api` recovers it. Without `--reload` a dead worker exits the container and `restart:` brings it back on its own. uvicorn's CLI reads `UVICORN_RELOAD` from the environment as a boolean, so `false`, `0`, or `no` turn it off just like removing the line.

Whenever reload is on, compose also sets `WATCHFILES_FORCE_POLLING=true`: on a Podman machine the bind mount is virtiofs, which emits no inotify events, so uvicorn's default watcher never fires (#271) — polling picks an edit up in about a second. Each poll stats every file under `/app` (including a `.venv` or `carbon-ui/node_modules` in the checkout), which costs CPU while idle — roughly half a core for a 30k-file checkout on a Podman machine; `WATCHFILES_POLL_DELAY_MS` (default `300`) trades detection latency for less of it. On Docker Desktop, where inotify works, set `WATCHFILES_FORCE_POLLING=false` in `.env` to keep the event-driven watcher.

### Frontend Development

The `carbon-ui` service builds from `carbon-ui/Dockerfile`. For faster iteration, run the frontend locally:

```bash
cd carbon-ui && pnpm install && pnpm dev   # Dev server on :3001
```

Then connect it to the Docker-hosted API at `http://localhost:8000`.

### CLI Agent Runner

Run agents from the command line without the UI:

```bash
# Interactive REPL with a specific agent
uv run python cli.py --agent text2sql

# One-shot query
uv run python cli.py --agent text2sql --prompt "What tables are in QIWS?"

# List all available agents, teams, and workflows
uv run python cli.py --list
```

The CLI uses the same in-process Mapepire backend as the API, reading `DB2i_*` from `.env`.

---

## Platform Setup

### macOS (Apple Silicon / Intel)

```bash
# Install Docker Desktop
brew install --cask docker
```

Launch Docker Desktop and wait for the whale icon to show "running." Then follow [Quick Start](#quick-start).

### Linux (x86_64 / aarch64)

**Docker:**

```bash
curl -fsSL https://get.docker.com | sh
sudo systemctl enable --now docker
```

**Podman** — see [Podman](#podman) section below.

### Windows

Install [Docker Desktop for Windows](https://www.docker.com/products/docker-desktop/) with the WSL 2 backend. Open a WSL terminal and follow [Quick Start](#quick-start).

### IBM Power (ppc64le)

Docker is not available on ppc64le. Use Podman with the `docker-compose` standalone binary:

```bash
sudo dnf install podman

# Install docker-compose v2 standalone (ppc64le binary)
sudo curl -SL https://github.com/docker/compose/releases/latest/download/docker-compose-linux-ppc64le \
  -o /usr/local/bin/docker-compose
sudo chmod +x /usr/local/bin/docker-compose

# Enable the Podman API socket
systemctl --user enable --now podman.socket
```

The database image (`agnohq/pgvector`) doesn't support ppc64le. Override it in `.env`:

```bash
IXORA_DB_IMAGE=ghcr.io/ibmi-agi/ixora-db:latest
```

During the private preview `ghcr.io/ibmi-agi/*` images are private — pulling
this override requires registry authentication (see
[GHCR Image Pull Fails](#ghcr-image-pull-fails)).

Then follow [Quick Start](#quick-start), substituting `podman compose` for `docker compose`.

---

## Podman

Podman works as a Docker drop-in replacement but needs a standalone compose provider.

### Install docker-compose

```bash
ARCH=$(uname -m)  # x86_64, aarch64, or ppc64le
sudo curl -SL "https://github.com/docker/compose/releases/latest/download/docker-compose-linux-${ARCH}" \
  -o /usr/local/bin/docker-compose
sudo chmod +x /usr/local/bin/docker-compose

# Verify
podman compose version
```

> `podman-compose` (the Python reimplementation) has compatibility gaps with healthcheck-based
> dependency ordering. Use the official `docker-compose` standalone binary instead.

### Enable the Podman API Socket

```bash
systemctl --user enable --now podman.socket

# Verify the socket exists
ls /run/user/$(id -u)/podman/podman.sock
```

### Run Ixora with Podman

All `docker compose` commands work identically as `podman compose`:

```bash
podman compose up -d
podman compose ps
podman compose logs -f agentos-api
podman compose down
```

---

## Troubleshooting

### Services Won't Start

```bash
# Check what's happening
docker compose ps
docker compose logs

# Check a specific service
docker compose logs agentos-api
```

### Inspecting the Container Environment

The API entrypoint can print the container's environment at boot for a one-off configuration check. It is off by default: container logs reach far more people (log shippers, support bundles, anyone with `docker logs`) than `.env` does.

```bash
PRINT_ENV_ON_LOAD=true docker compose up -d agentos-api
docker compose logs agentos-api | head -80
```

Values of variables whose names contain `KEY`, `TOKEN`, `PASS`, `SECRET`, or `URL` print as `********`; everything else prints as-is. Unset it (or set `false`) once you have what you need.

### Port Already in Use

```bash
# Find what's using the port
lsof -i :8000   # or :3000, :5432

# Kill it or change the port in compose.yaml
```

### API Shows `unhealthy`

`docker ps` shows `agentos-api` as `(unhealthy)` once `/health` stops answering. With `UVICORN_RELOAD=1` that is the reload supervisor outliving its worker (see [Hot Reload](#hot-reload-opt-in)) — `docker compose restart agentos-api` recovers it. Otherwise read `docker compose logs agentos-api` for the boot error.

### API Starts But Agents Fail

IBM i tool calls run inside the API, so the failure shows up in the tool envelope (`ixora.error.code`) and in the API log:

```bash
docker compose logs agentos-api | grep -i mapepire
```

Common causes:
- **IBM i unreachable** (`RUNTIME_MAPEPIRE_UNREACHABLE`) — verify `DB2i_HOST` / `DB2_PORT` are correct and the system is up
- **Bad credentials** (`RUNTIME_MAPEPIRE_AUTH_FAILED`) — verify `DB2i_USER` and `DB2i_PASS` in `.env`, then `docker compose up -d agentos-api` to recreate the container with the new values
- **Mapepire not enabled** — ensure the Mapepire server is running on your IBM i (default port 8076)
- **Slow query** (`RUNTIME_MAPEPIRE_TIMEOUT`) — raise `MCP_TOOL_TIMEOUT_SECONDS` (default 30)
- **Write rejected** (SQLSTATE 42505 or `PREFLIGHT_READ_ONLY_VIOLATION`) — the default `DB2i_JDBC_OPTIONS=access=read call` is the read-only floor; set `access=all` only if the stack should be allowed to write

### Database Connection Issues

With `WAIT_FOR_DB=True` (the default in `compose.yaml`), the API container blocks at boot until Postgres answers, logging `database not ready (...)` once a second; after 300 s it exits with `Timed out after 300s waiting for database at agentos-db:5432` and restarts. If you see that, the database itself is the problem:

```bash
# Check if PostgreSQL is running
docker compose logs agentos-db

# Connect directly to verify
docker compose exec agentos-db psql -U ai -d ai -c "SELECT 1"
```

### Rebuild Everything from Scratch

```bash
docker compose down -v          # Stop and remove all volumes
docker compose build --no-cache # Rebuild all images
docker compose up -d            # Start fresh
```

### "Cannot connect to the Docker daemon"

Docker Desktop is not running. Start it:
- **macOS**: Open Docker Desktop from Applications
- **Linux**: `sudo systemctl start docker`
- **Podman**: `systemctl --user start podman.socket`

### GHCR Image Pull Fails

If you see `unauthorized`/`denied` when pulling any `ghcr.io` image:

```bash
echo "$GITHUB_TOKEN" | docker login ghcr.io -u USERNAME --password-stdin
```

Use a GitHub PAT with `read:packages` scope.

During the private preview the `ghcr.io/ibmi-agi/*` images (`ixora-api`,
`ixora-ui`, `ixora-db`) are **private** — anonymous pulls
are denied by design. Preview participants using the `ixora` CLI should run
`ixora stack register` with their preview access token instead of a manual
`docker login`; contributors with repo access can log in with their own PAT
as above.

---

## Quick Reference

```bash
# Core (no auth)
docker compose up -d
docker compose down

# With auth
docker compose -f compose.yaml -f compose.auth.yaml up -d

# With auth + admin dashboard
docker compose -f compose.yaml -f compose.auth.yaml --profile auth up -d

# With knowledge base (RAG)
docker compose --profile rag up -d

# Multi-instance API server
docker compose --profile multi up -d

# Combine profiles
docker compose -f compose.yaml -f compose.auth.yaml --profile auth --profile rag up -d

# Logs, status, restart
docker compose ps
docker compose logs -f agentos-api
docker compose restart agentos-api

# Clean slate
docker compose down -v
```
