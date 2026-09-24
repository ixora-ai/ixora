---
name: ixora-railway
description: Operate Ixora's internal test deployment on Railway. Redeploy its services from a checkout, sync variables from .env.railway, check health and logs, and troubleshoot a failed build or boot. Railway is for internal testing only and is not a way to deploy Ixora; users deploy with Docker or Podman through `ixora stack`. Use when the user mentions the Railway test deployment, the ixora, system-ui or rag-api Railway services, railway_redeploy.sh, railway_env.sh or .env.railway. For general Railway operations, use use-railway.
---

# Ixora on Railway (internal test)

Railway hosts an internal test deployment of Ixora. It is outside the platform's deploy path: the supported deployment is Docker or Podman, driven by `ixora stack` ([docs/docker-guide.md](../../../docs/docker-guide.md)). Do not offer Railway to a user as a way to run Ixora, and keep it out of platform deploy code and user docs.

## Services

| Script name | Railway service | Built from |
|---|---|---|
| `api` | `ixora` | `Dockerfile.railway`, entrypoint `scripts/entrypoint.railway.sh` |
| `system-ui` | `system-ui` | `Dockerfile.system-ui` (the `system-ui/` app) |
| `opensearch` | `opensearch` | `Dockerfile.opensearch` |
| `rag` | `rag-api` | `Dockerfile.rag` |
| none | `pgvector` | Railway template; the API's Postgres |

The API runs the app named by `AGENTOS_APP` (default `app.main:app`). `app.multi_main:app` mounts the instance at `/full` and serves `/healthz` at the root; `app.main:app` serves agno's `/health` at the root.

## Common operations

Run these from a checkout linked to the Railway project; `railway status` shows the link.

```bash
./scripts/railway_redeploy.sh api             # upload this checkout and rebuild (also: system-ui, opensearch, rag, all)
./scripts/railway_redeploy.sh api --restart   # restart the running deployment, no rebuild
./scripts/railway_env.sh api                  # push the [api] section of .env.railway, without deploying
railway service status --all
railway logs --service ixora --lines 100      # --build for build logs
curl -s https://<ixora-domain>/healthz
```

`.env.railway` routes each variable to a service with `# [api]`, `# [system-ui]` and `# [opensearch]` section markers; `example.env.railway` is the template. The `# [deploy]` section only feeds `railway_up.sh`. [docs/railway.md](../../../docs/railway.md) covers first-time setup with `railway_up.sh` and `railway_multi_up.sh`.

## Gotchas

- `railway_redeploy.sh` runs `railway up`, which uploads the working directory as it is: uncommitted edits included, `.gitignore`d paths left out. It does not deploy `main`. Deploy from a clean checkout of the ref you mean to test.
- A merge to `main` deploys the `ixora` service only while that service has a GitHub source trigger, and the trigger has been switched off at times. Check the service's source settings (use-railway) before assuming a merge deployed.
- `railway redeploy` redeploys the latest deployment as it was built. Local code and Dockerfile changes need `railway up`, which the script runs.
- `railway_env.sh` sets variables with `--skip-deploys`, and the API reads its environment only at boot. Restart or redeploy afterwards.
- `VITE_API_URL` is compiled into the system-ui bundle. After changing it, redeploy system-ui; a restart keeps the old value.
- Never sync `RAILWAY_*`, the API's `DB_*` variables or `RAG_API_URL`. `railway_up.sh` sets them once as references to other services.
- `railway variable list --kv` prints secret values into the transcript. List names with `railway variable list --service ixora --json | jq 'keys'`.
- The deploy scripts and `example.env.railway` still set pre-v1 variables: `DB2i_*`, `MCP_AUTH_MODE`, `AUTH_ENABLED`, `AUTH_MASTER_KEY`, `AUTH_ENCRYPTION_KEY`, `OS_SECURITY_KEY` and `EXA_API_KEY`. v1 reads none of them. Read [references/v1-instance.md](references/v1-instance.md) before deploying a v1 build, or when the API does not boot or nobody can sign in.
- `app.multi_main:app` does not start agno's scheduler. Schedules run only under `app.main:app` with `IXORA_SCHEDULER=true`.
