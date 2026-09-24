# Railway (internal test deployment)

> **Internal testing only.** Railway is not a supported way to deploy Ixora. Users deploy with Docker or Podman through `ixora stack` ([docker-guide.md](docker-guide.md)). Keep Railway out of platform deploy code and user docs.

This page covers first-time setup of the Railway test project. Day-to-day operations (redeploy, variable sync, logs) are in the `ixora-railway` skill (`.agents/skills/ixora-railway/`).

## Services

| Service | Port | Built from | Purpose |
|---|---|---|---|
| `ixora` | `$PORT` (exposed) | `Dockerfile.railway`, entrypoint `scripts/entrypoint.railway.sh` | AgentOS API. Reaches the IBM i over Mapepire (port 8076). |
| `pgvector` | internal | Railway template | The API's Postgres |
| `system-ui` | 80 (exposed) | `Dockerfile.system-ui` | Optional. Pre-v1 admin dashboard; it does not work against a v1 API (see [Optional services](#optional-services)). |
| `opensearch` | 9200 (internal) | `Dockerfile.opensearch` | Optional. OpenSearch with the IBM i documentation snapshot |
| `rag-api` | 8000 (internal) | `Dockerfile.rag` | Optional. RAG retrieval API with the embedding model baked in |

Services reach each other over Railway internal DNS, for example `http://rag-api.railway.internal:8000`.

## App modes

`AGENTOS_APP` picks the app the `ixora` service runs:

| `AGENTOS_APP` | Entry point | Routes |
|---|---|---|
| `app.main:app` (default) | `app/main.py` | One instance at the root. Health at `/health`. |
| `app.multi_main:app` | `app/multi_main.py` | Instances from `app/config/instances.yaml`, today one at `/full`. `/healthz` and `/instances` at the root. See [Multi-instance mode](#multi-instance-mode). |

`app.multi_main:app` does not start the scheduler. Schedules run only under `app.main:app` with `IXORA_SCHEDULER=true`.

To switch an existing deployment, set the variable and redeploy:

```bash
railway variables --set "AGENTOS_APP=app.multi_main:app" --service ixora   # or app.main:app
./scripts/railway_redeploy.sh api
```

## First deployment

`railway_up.sh` and `example.env.railway` predate v1. The script still exits unless `DB2i_HOST` is set, and it passes pre-v1 variables that v1 ignores: `DB2i_*`, `DB2_PORT`, `MCP_AUTH_MODE`, `AUTH_ENABLED`, `AUTH_MASTER_KEY`, `AUTH_ENCRYPTION_KEY`. Steps 4 to 6 below are the v1 setup the script does not do.

1. Install the Railway CLI and sign in:

   ```bash
   npm install -g @railway/cli    # or: brew install railway
   railway login
   ```

2. Create `.env.railway` from the template and set `ANTHROPIC_API_KEY`. Set `DB2i_HOST` to any value; only the script reads it.

   ```bash
   cp example.env.railway .env.railway
   ```

3. Deploy. The script creates the project, deploys pgvector and the API, and prints the public URL (3 to 5 minutes).

   ```bash
   ./scripts/railway_up.sh          # AGENTOS_APP=app.main:app
   ./scripts/railway_multi_up.sh    # same, with AGENTOS_APP=app.multi_main:app
   ```

4. Attach a volume at `/data`, with the `ixora` service linked, before anyone stores a connection. The vault key file (`IXORA_VAULT_KEY_FILE`, default `/data/ixora-vault.key`) encrypts stored passwords and instance secrets. Without a volume, the next deploy loses the key and the API refuses to boot with `Vault key file ... is missing but the vault holds N secret(s)`.

   ```bash
   railway volume add --mount-path /data
   ```

5. Invite the first admin inside the API container, then redeem the printed `ixc_` code (valid 72 hours) with the CLI. Drop `/full` from the URL under `app.main:app`.

   ```bash
   railway ssh -s ixora -- python -m auth invite admin --role admin
   ixora instances add --id railway --agentos-url https://<domain>.up.railway.app/full --invite <code>
   ```

6. Add an IBM i connection. IBM i credentials come from stored connections, never from variables.

   ```bash
   ixora --instance railway connections add --host <ibmi-host> --user <USER>
   ```

7. Check it:

   ```bash
   curl -s https://<domain>.up.railway.app/healthz   # multi_main: {"status":"ok","instances_count":1}
   curl -s https://<domain>.up.railway.app/health    # main
   ixora --instance railway agents list
   ```

Volume permission errors and admin recovery are covered in the skill's `references/v1-instance.md`.

## Optional services

Set these under `[deploy]` in `.env.railway` before running `railway_up.sh`:

- `DEPLOY_RAG=true`: adds `opensearch` and `rag-api`, and sets `RAG_API_URL` on the API. First builds are large: about 917 MB of snapshot data and 90 MB of model weights. No deployed agent calls the RAG service today ([rag-integration.md](rag-integration.md)).
- `DEPLOY_SYSTEM_UI=true`: adds `system-ui`. Its API key and connection pages call `/auth/keys` and `/auth/connections`, which v1 does not serve. Use the CLI or the bundled web UI instead.

## Environment variables

| File | Purpose | In git |
|---|---|---|
| `example.env.railway` | Railway template | Yes |
| `.env.railway` | Railway values | No |

`.env.railway` routes each variable to a service with `# [service]` section markers (`[api]`, `[system-ui]`, `[opensearch]`). Variables before any marker go to `api`. `railway_env.sh` skips `[deploy]`; only `railway_up.sh` reads it.

```bash
./scripts/railway_env.sh              # sync all services
./scripts/railway_env.sh api          # sync the [api] section only (name several to sync several)
./scripts/railway_redeploy.sh api     # the API reads its environment only at boot
```

`railway_env.sh` sets variables with `--skip-deploys`, so redeploy or restart afterwards.

Do not put these in `.env.railway`. `railway_up.sh` sets them once as references to other services:

- `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASS`, `DB_DATABASE`
- `RAG_API_URL`
- `RAILWAY_DOCKERFILE_PATH`, `PORT`, `RUNTIME_ENV`, `WAIT_FOR_DB`
- Every `RAILWAY_*` variable Railway injects

### API variables v1 reads

| Variable | Source | Purpose |
|---|---|---|
| `RAILWAY_DOCKERFILE_PATH` | `railway_up.sh` (`Dockerfile.railway`) | Selects the API Dockerfile |
| `AGENTOS_APP` | Optional | See [App modes](#app-modes) |
| `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASS`, `DB_DATABASE` | pgvector references | Postgres connection |
| `DB_DRIVER` | `railway_up.sh` | `postgresql+psycopg` |
| `ANTHROPIC_API_KEY` | `.env.railway` | Model provider key. A set variable wins over an instance secret (`ixora secrets set`). |
| `IXORA_VAULT_KEY_FILE` | Optional | Vault key path; default `/data/ixora-vault.key` |
| `AUTH_RATE_LIMIT` | Optional | Sign-in rate limit; default `100/60` |
| `CORS_ORIGINS` | Optional | Comma-separated origins; default `*` |
| `PARALLEL_API_KEY`, `SLACK_TOKEN` | Optional | Web research and Slack |
| `RAG_API_URL` | Reference, with `DEPLOY_RAG=true` | `http://${{rag-api.RAILWAY_PRIVATE_DOMAIN}}:8000` |
| `LOG_LEVEL` | `railway_up.sh` (`ERROR`) | Agno and ixora log level. Uvicorn stays at `error`, set in `scripts/entrypoint.railway.sh`. |
| `WAIT_FOR_DB` | `railway_up.sh` (`True`) | Wait for Postgres before starting |
| `RUNTIME_ENV` | `railway_up.sh` (`prd`) | Production mode |

`IXORA_AUTH` defaults to `token`: every request except the public routes needs a credential.

### Other services

| Service | Variable | Value |
|---|---|---|
| `system-ui` | `VITE_API_URL` | API URL, compiled into the bundle. Redeploy after changing it. |
| `opensearch` | `OPENSEARCH_JAVA_OPTS` | Heap, for example `-Xms4g -Xmx4g` |
| `opensearch` | `KB_URL` | Snapshot download URL |
| `rag-api` | `OPENSEARCH_HOST` | `${{opensearch.RAILWAY_PRIVATE_DOMAIN}}` |
| `rag-api` | `OPENSEARCH_PORT`, `OPENSEARCH_INDEX`, `MODEL_PATH` | `9200`, `ibmi-docs`, `/models/all-MiniLM-L6-v2` |

## Redeploy

```bash
./scripts/railway_redeploy.sh api              # upload this checkout and rebuild
./scripts/railway_redeploy.sh all              # every service
./scripts/railway_redeploy.sh api --restart    # restart without rebuilding
```

| Script name | Railway service |
|---|---|
| `api` | `ixora` |
| `system-ui` | `system-ui` |
| `opensearch` | `opensearch` |
| `rag` | `rag-api` |

`railway_redeploy.sh` uploads the working directory as it is, uncommitted edits included. A merge to `main` deploys `ixora` only while the service has a GitHub source trigger; check before assuming a merge deployed.

## Multi-instance mode

Under `app.multi_main:app`, `/healthz`, `/instances`, and `/` answer without a credential; each instance's API is under its mount, for example `/full/agents`. To mount another instance, add it to `app/config/instances.yaml`, or point the service at another file with `IAASSIST_INSTANCES_CONFIG`. Routes, config keys, and shared state are in [instances.md](instances.md).

## Logging

Railway limits logs to 500 lines per second. The API runs with `LOG_LEVEL=ERROR` and uvicorn `--log-level error`. To raise it for a while:

```bash
railway variables --set "LOG_LEVEL=INFO" --service ixora
```

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| 502 Bad Gateway | The API is still starting. Wait about 30 seconds. `app.multi_main:app` takes longer. |
| Build succeeds but the container is unchanged | Check `railway deployment list --service <name>`. For a `FAILED` build, read `railway logs --build <deployment-id> --lines 50`. Common causes: `chmod` on a non-root image (`Operation not permitted`), `mkdir` on a root-owned directory (`Permission denied`). |
| Boot fails: `Vault key file ... is missing` | The key was lost on redeploy. Attach a volume at `/data` (step 4) and restore the key file. |
| Nobody can sign in | Invite an admin inside the container (step 5). For an existing user the same command issues a reset code. |
| Browser UI reports "Failed to connect" | CORS. With an explicit `CORS_ORIGINS` list on `ixora`, include every UI origin, and `https://os.agno.com` to use the Agno UI. The default `*` allows any origin. |
| `Railway rate limit of 500 logs/sec reached` | Lower `LOG_LEVEL` (see [Logging](#logging)). |
| Tool envelopes show `RUNTIME_MAPEPIRE_UNREACHABLE` or `RUNTIME_MAPEPIRE_AUTH_FAILED` | Check the connection with `ixora --instance railway connections check <name>`, and that Mapepire runs on port 8076. |
| OpenSearch runs out of memory | Set `OPENSEARCH_JAVA_OPTS="-Xms4g -Xmx4g"`. The 118,000-chunk snapshot needs about 4 GB of heap. |
| RAG API cannot reach OpenSearch | Check `railway logs --service opensearch` for the snapshot restore, which runs on first boot. |

## Files

| File | Purpose |
|---|---|
| `Dockerfile.railway` | API image |
| `Dockerfile.system-ui` | System UI image (Node build, served by nginx) |
| `Dockerfile.opensearch` | OpenSearch with the snapshot downloaded at build time |
| `Dockerfile.rag` | RAG API with the embedding model baked in |
| `scripts/entrypoint.railway.sh` | Waits for the database, then starts uvicorn |
| `scripts/entrypoint.opensearch.sh` | Starts OpenSearch and restores the snapshot on first boot |
| `railway.json` | Build and deploy config; `RAILWAY_DOCKERFILE_PATH` picks the Dockerfile per service |
| `scripts/railway_up.sh`, `scripts/railway_multi_up.sh` | One-shot project creation |
| `scripts/railway_redeploy.sh` | Redeploy services from the local checkout |
| `scripts/railway_env.sh` | Sync `.env.railway` to Railway |
| `example.env.railway` | Variable template |
