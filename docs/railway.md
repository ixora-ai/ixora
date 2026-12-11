# Railway (internal test deployment)

> **Internal testing only.** Railway is not a supported way to deploy Ixora. Users deploy with Docker or Podman from the release compose file ([config.md → Release compose](config.md#release-compose)). Keep Railway out of platform deploy code and user docs.

This page covers deploying the API and its Postgres to Railway, and switching on auto-deploy from `main`. Day-to-day operations (redeploy, logs, troubleshooting) are also in the `ixora-railway` skill (`.agents/skills/ixora-railway/`).

## Services

| Service | Port | Built from | Purpose |
|---|---|---|---|
| `ixora` | 8000 (public domain) | The release `Dockerfile`, with a start command | AgentOS API (`app.main:app`). Reaches the IBM i over Mapepire (port 8076). |
| `pgvector` | 5432 (private) | `pgvector/pgvector:pg18` image, volume at `/var/lib/postgresql` | The API's Postgres |

The API reaches Postgres over private networking at `pgvector.railway.internal:5432`. Postgres has no public TCP proxy; use `railway connect pgvector --ssh` to reach it from a laptop.

The API builds from the same `Dockerfile` as the released image. Railway's start command replaces the image's `ENTRYPOINT`, so it names the entrypoint before uvicorn: `/app/scripts/entrypoint.sh uvicorn app.main:app --host 0.0.0.0 --port 8000 --log-level error`. The entrypoint waits for Postgres, then starts uvicorn.

## Projects and environments

The Railway project is `ixora`. Each environment (`production`, `v1`, ...) holds its own instances of the services, with their own variables, volumes and domains. Service names are unique per project, so the same names work in every environment.

`railway_up.sh` and the `railway` commands below act on the environment linked to the current directory:

```bash
railway status                    # project and environment for this directory
railway environment link v1       # switch this directory to v1
```

A link is per directory: a worktree can point at `v1` while the main checkout stays on `production`.

## Deploy

1. Install the Railway CLI (5.28 or later), jq and openssl, and sign in:

   ```bash
   brew install railway jq    # or: npm install -g @railway/cli
   railway login
   ```

2. Pick the target. In a directory that is not linked, the script creates the `ixora` project. For a new environment in the existing project, create it and link it:

   ```bash
   railway environment new v1
   railway environment link v1
   ```

3. Optional: create `.env.railway` from the template. The script sets every variable in it on the API.

   ```bash
   cp example.env.railway .env.railway
   ```

4. Deploy from a clean checkout of the ref to test. `railway up` uploads the working directory as it is: uncommitted edits included, `.gitignore`d paths left out.

   ```bash
   ./scripts/railway_up.sh
   ```

   The script:
   - creates `pgvector` with a generated password and a volume, unless the environment already has it;
   - creates or updates `ixora`: the variables in [API variables](#api-variables), the start command, the `/health` check and a volume at `/data`;
   - generates the public domain once, and uploads the checkout. The build takes about 5 minutes.

   Re-running it is safe, and it is how to push `.env.railway` changes: it keeps Postgres, the volumes and the domain, re-applies the API's variables, and redeploys.

5. Create the first admin with a bootstrap sign-in key. Generate the key locally, give the API only its SHA-256 (setting the variable redeploys), and sign in with the key once the deployment succeeds. At boot the API creates the principal `admin` for that hash ([auth/README.md](../auth/README.md)).

   ```bash
   KEY=$(uv run python -c 'from auth.principals import generate_token; print(generate_token())')
   railway variable set "IXORA_ADMIN_TOKEN_SHA256=$(printf %s "$KEY" | shasum -a 256 | cut -d' ' -f1)" --service ixora
   ixora instances add --id railway --agentos-url https://<domain>.up.railway.app --agentos-key "$KEY"
   unset KEY
   ```

   To invite another admin or recover a locked-out one, run the invite inside the container and redeem the printed `ixc_` code (valid 72 hours). `railway ssh` needs an SSH key on your Railway account (`railway ssh keys add`, once).

   ```bash
   railway ssh -s ixora -- python -m auth invite <name> --role admin
   ixora instances add --id railway --agentos-url https://<domain>.up.railway.app --invite <code>
   ```

6. Add the model providers, if `.env.railway` did not set their keys. Each applies at once, with no redeploy or restart. A key set as a Railway variable makes that provider an environment provider, which the API cannot change.

   ```bash
   ixora -i railway models providers add anthropic   # prompts for the key
   ixora -i railway models providers add openai      # knowledge embeddings need it
   ixora -i railway models add openai:gpt-4.1        # more models for the catalog
   ```

7. Add a connection. Database credentials come from stored connections, never from variables. For an IBM i, its Mapepire port must be reachable from Railway.

   ```bash
   ixora -i railway connections add acmedev --type ibmi --host db.example.com --user DEVUSER
   ```

8. Check it:

   ```bash
   curl -s https://<domain>.up.railway.app/health
   ixora -i railway agents list
   ```

### Vault key

The vault key file (`IXORA_VAULT_KEY_FILE`, default `/data/ixora-vault.key`) encrypts stored connection passwords, model provider keys and instance secrets, and the access-token signing keys derive from it. It lives on the `/data` volume, so it survives redeploys. Keep a copy of it: a database restored without its key decrypts nothing. Without the volume, the next deploy after anyone stores a password refuses to boot with `Vault key file ... is missing but the vault holds N secret(s)`.

## Redeploy and restart

```bash
./scripts/railway_up.sh                              # re-apply variables and deploy this checkout
railway up --service ixora -d -m "<summary>"         # deploy this checkout only
railway redeploy --service ixora -y                  # the last build, with the current variables
railway restart --service ixora -y                   # the running deployment; picks up stored secrets
railway deployment list --service ixora              # newest first
railway logs --service ixora --lines 100             # --build for build logs
```

A changed Railway variable needs a new deployment (`redeploy`, `up` or the script); `restart` keeps the variables the deployment started with.

Back up the database before deploying a build that moves roles into agno's role store: its first boot drops `ixora.principals.role`, so the previous image cannot boot against the migrated database. The overlap, the migration and the checks after it are in the [release note](release-notes/roles-audit-mcp.md#upgrade-a-running-instance).

## Auto-deploy from `main`

Railway's GitHub trigger deploys `ixora` on every push to a branch, from the repo's `Dockerfile`, with the same variables, start command and volume. Connect it to `main`.

In the dashboard: the environment's `ixora` service → Settings → Source → Connect Repo `ixora-ai/ixora`, branch `main`, and turn on Wait for CI so a push deploys only after its GitHub checks pass. The Railway GitHub app needs access to `ixora-ai/ixora`.

The same from the CLI, in a directory linked to the environment:

```bash
railway environment edit --service-config ixora source.repo ixora-ai/ixora
railway environment edit --service-config ixora source.branch main
railway environment edit --service-config ixora source.checkSuites true
```

Check the service's source before assuming a merge deployed: the trigger can be switched off, and `railway up` from a checkout deploys over it until the next push.

## Environment variables

`.env.railway` (template `example.env.railway`, not in git) holds the variables the script sets on the API. Do not put the script's own wiring there (the table below) or any `RAILWAY_*` variable Railway injects; the script's values win anyway.

### API variables

| Variable | Set by | Value and purpose |
|---|---|---|
| `RAILWAY_DOCKERFILE_PATH` | `railway_up.sh` | `Dockerfile`, the release image |
| `RAILWAY_RUN_UID` | `railway_up.sh` | `0`. Railway mounts volumes root-owned; the image's non-root user could not write `/data`. |
| `DB_HOST`, `DB_USER`, `DB_PASS`, `DB_DATABASE` | `railway_up.sh` | References to `pgvector` (`RAILWAY_PRIVATE_DOMAIN`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`) |
| `DB_PORT`, `WAIT_FOR_DB` | `railway_up.sh` | `5432`, `True` |
| `PORT` | `railway_up.sh` | `8000`. Railway routes the domain and health check to it; the scheduler calls the API on `127.0.0.1:8000`. |
| `IXORA_SCHEDULER` | `railway_up.sh` | `true`: schedules fire |
| `FORWARDED_ALLOW_IPS` | `railway_up.sh` | `*`: Railway's edge proxy is the only way in, so the rate limit trusts its client IPs, and `/mcp/server-card` publishes an `https` URL |
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` | `.env.railway` | Optional. A key set here makes that provider an environment provider: it wins over a stored provider, and changing it needs a redeploy. Otherwise add providers after sign-in with `ixora models providers add`, with no redeploy. |
| `LOG_LEVEL` | `.env.railway` | `ERROR` in the template. Railway drops logs above 500 lines per second. |
| `PARALLEL_API_KEY`, `SLACK_TOKEN`, `CORS_ORIGINS`, `IXORA_*` models | `.env.railway` | Optional; see [config.md](config.md) |

`IXORA_AUTH` defaults to `token`: every request except the public routes needs a credential.

`pgvector` gets `POSTGRES_USER=ai`, `POSTGRES_DB=ai` and a generated `POSTGRES_PASSWORD`. Postgres keeps the password it was initialized with; changing the variable later breaks the API's login.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Deployment stays `DEPLOYING`, then fails the health check | The API did not answer `/health` within 5 minutes. Read `railway logs --service ixora`: a database it cannot reach makes the entrypoint exit after 300 s. |
| `fe_sendauth: no password supplied` | The API deployed before `pgvector` had its variables, so `DB_PASS` resolved empty. `railway redeploy --service ixora -y` re-resolves it. |
| Build fails | `railway logs --build <deployment-id> --lines 50`. |
| Boot fails: `Vault key file ... is missing` | The `/data` volume is missing or was replaced. Attach it and restore the key file (see [Vault key](#vault-key)). |
| Boot fails: cannot create the vault key file | `/data` is not writable: check `RAILWAY_RUN_UID=0` on `ixora`. |
| Nobody can sign in | Set a bootstrap key, or invite an admin inside the container (Deploy, step 5). |
| Agent runs fail with a missing model key | Add the provider with `ixora -i railway models providers add <name>` (no restart), or set its key as a Railway variable and redeploy (Deploy, step 6). |
| `Railway rate limit of 500 logs/sec reached` | Set `LOG_LEVEL=ERROR` in `.env.railway` and re-run the script. |
| Tool envelopes show `RUNTIME_MAPEPIRE_UNREACHABLE` or `RUNTIME_MAPEPIRE_AUTH_FAILED` | Check the connection with `ixora -i railway connections check <name>`, and that Railway can reach Mapepire on port 8076. |

## Files

| File | Purpose |
|---|---|
| `scripts/railway_up.sh` | Deploy Postgres and the API into the linked environment; re-run to update |
| `example.env.railway` | Template for `.env.railway` |
| `Dockerfile`, `scripts/entrypoint.sh` | The release image and its entrypoint, shared with the release compose file |
