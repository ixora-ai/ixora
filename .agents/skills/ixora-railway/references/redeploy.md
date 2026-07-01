# Redeploying Services

All Ixora Railway services are Docker-based (each has its own Dockerfile). The `ixora` API auto-deploys on commits to main via GitHub integration. All other services require manual redeploy.

## Quick reference

```bash
./scripts/railway_redeploy.sh mcp              # MCP server
./scripts/railway_redeploy.sh system-ui        # System UI
./scripts/railway_redeploy.sh mcp api          # Multiple services
./scripts/railway_redeploy.sh all              # Everything
./scripts/railway_redeploy.sh api --restart    # Restart without rebuild
```

The script maps friendly names to Railway service names and runs `railway up --service <name> -d` which uploads the codebase and triggers a Docker build.

## Service-specific notes

### MCP server (`ibmi-mcp-server`)

**Dockerfile:** `Dockerfile.mcp` — extends `ghcr.io/ibm/ibmi-mcp-server:<version>`, copies `tools/` YAML into the image, adds RSA key entrypoint.

**When to redeploy:**
- After bumping the MCP server version in `Dockerfile.mcp` (`FROM` tag)
- After editing `tools/*.yaml` (tools are COPYed into the image, not mounted)
- After editing `scripts/entrypoint.mcp.sh`

**Version upgrade workflow:**
1. Update `FROM ghcr.io/ibm/ibmi-mcp-server:v0.X.Y` in `Dockerfile.mcp`
2. Update `image: ghcr.io/ibm/ibmi-mcp-server:v0.X.Y` in `compose.yaml` (local dev)
3. `./scripts/railway_redeploy.sh mcp`
4. Verify: `railway logs --service ibmi-mcp-server --lines 5` — look for `applicationVersion`

### API (`ixora`)

**Dockerfile:** `Dockerfile.railway` — Python 3.12, multi-stage build with uv.

**Auto-deploys on git push to main.** Manual redeploy only needed for:
- Force-rebuilding after env var changes
- Restarting the process (`--restart`)

### System UI (`system-ui`)

**Dockerfile:** `Dockerfile.system-ui` — Node build, nginx SPA.

**When to redeploy:**
- After changing `VITE_API_URL` (build-time variable baked into the SPA)
- After frontend code changes in `carbon-ui/`

### OpenSearch / RAG API

**Dockerfiles:** `Dockerfile.opensearch`, `Dockerfile.rag` — large images with baked-in data.

Rarely need redeployment. First builds are large (~917 MB for OpenSearch snapshot, ~90 MB for embedding model).

## Tips and tricks

### Use `railway up`, not `railway redeploy`, for Dockerfile changes

`railway redeploy` reuses the cached image digest from the last deployment. It does **not** pick up changes to the Dockerfile or base image tags. Always use `railway up` (which `railway_redeploy.sh` does) when the Dockerfile has changed.

`railway redeploy` is only useful for rebuilding from the same source (e.g., after env var changes trigger a rebuild).

### Restart vs. redeploy

- `--restart` → `railway restart`: Restarts the container without rebuilding. Fast. Use after env var changes that don't require a rebuild.
- Default → `railway up`: Uploads code and triggers a full Docker build. Use when code or Dockerfiles changed.

### Build caching on Railway

Railway caches Docker layers. The Ixora API Dockerfile uses a split-layer strategy:
- **Layer 1** (`requirements-heavy.txt`): Native extensions (numpy, uvloop, sqlalchemy, etc.) — rarely changes, cached.
- **Layer 2** (`requirements.txt`): Full dependency lockfile — only rebuilds changed packages.

This means most API redeploys are fast unless heavy dependencies changed.

### Sync env vars before redeploying

When changing environment variables:

```bash
# 1. Edit .env.railway
# 2. Sync to Railway (without triggering deploys)
./scripts/railway_env.sh mcp api
# 3. Redeploy to pick up changes
./scripts/railway_redeploy.sh mcp api
```

### Check deployment status

```bash
railway service status --all                              # All services
railway logs --service ibmi-mcp-server --lines 50         # Runtime logs
railway logs --service ibmi-mcp-server --build --lines 50 # Build logs
```

### Cache-busting a build

If Railway serves a cached build and you need a fresh one:

```bash
railway variable set "CACHEBUST=$(date +%s)" --service ibmi-mcp-server
./scripts/railway_redeploy.sh mcp
```

### Local dev: always restart after Python changes

Docker Compose mounts source via `.:/app` volume, but uvicorn's reload watcher doesn't always catch changes — especially new files, import changes, or startup modules. Always `docker compose restart agentos-api` after editing Python code locally.
