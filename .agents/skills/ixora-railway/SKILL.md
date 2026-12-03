---
name: ixora-railway
description: Operate Ixora's internal test deployment on Railway. Deploy or update the API and its Postgres with railway_up.sh, redeploy from a checkout, check health and logs, connect auto-deploy from main, and troubleshoot a failed build or boot. Railway is for internal testing only and is not a way to deploy Ixora; users deploy with Docker or Podman from the release compose file. Use when the user mentions the Railway test deployment, the ixora or pgvector Railway services, a Railway environment such as v1, railway_up.sh or .env.railway. For general Railway operations, use use-railway.
metadata:
  internal: true
---

# Ixora on Railway (internal test)

Railway hosts an internal test deployment of Ixora. It is outside the platform's deploy path: the supported deployment is Docker or Podman, from the release compose file ([docs/config.md → Release compose](../../../docs/config.md#release-compose)). Do not offer Railway to a user as a way to run Ixora, and keep it out of platform deploy code and user docs.

## Services

| Railway service | Built from |
|---|---|
| `ixora` | The release `Dockerfile`; start command `/app/scripts/entrypoint.sh uvicorn app.main:app ...` |
| `pgvector` | `pgvector/pgvector:pg18` image; the API's Postgres, private networking only |

The project is `ixora`; each environment (`production`, `v1`, ...) has its own instances, variables, volumes and domain.

## Common operations

Run these from a checkout linked to the Railway project. They act on the linked environment: `railway status` shows it, `railway environment link <env>` switches it. The link is per directory, so a worktree can target another environment than the main checkout.

```bash
./scripts/railway_up.sh                        # create or update pgvector + ixora, push .env.railway, deploy this checkout
railway up --service ixora -d -m "<summary>"   # deploy this checkout only
railway redeploy --service ixora -y            # last build, current variables
railway restart --service ixora -y             # same deployment; picks up stored secrets
railway deployment list --service ixora
railway logs --service ixora --lines 100       # --build for build logs
curl -s https://<ixora-domain>/health
```

[docs/railway.md](../../../docs/railway.md) covers the first deployment (first admin, model keys, IBM i connection), the variables the script sets, auto-deploy from `main`, and troubleshooting.

## Gotchas

- `railway up` uploads the working directory as it is: uncommitted edits included, `.gitignore`d paths left out. Deploy from a clean checkout of the ref you mean to test.
- A merge to `main` deploys only while the environment's `ixora` service has a GitHub source trigger. Check the service's source (use-railway) before assuming a merge deployed. Do not connect `main` to an environment whose database is newer than `main`'s code.
- Variables are fixed per deployment: after changing one, redeploy (`railway redeploy`, `railway up` or the script); `restart` keeps the old values.
- Never change `POSTGRES_PASSWORD` on `pgvector`: Postgres keeps the password it was initialized with, and the API's `DB_PASS` references the variable.
- Service names are unique per project, so `railway add` cannot create `ixora` in a second environment. `railway_up.sh` gives the existing service an instance there with the API's `environmentPatchCommit`; `railway environment edit` refuses services the environment lacks.
- `railway variable list --kv` prints secret values into the transcript. List names with `railway variable list --service ixora --json | jq 'keys'`.
- Railway stops reading `railway.json` / `railway.toml` on 2026-12-01; the repo has none. Service settings live in Railway, set by `railway_up.sh`.
