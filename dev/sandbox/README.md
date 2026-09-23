# Dev sandbox

Runs an ixora worktree (API) and an ixora-cli worktree (CLI) together on Podman,
isolated from `~/.ixora` and the real `ixora` stack: compose project
`ixora-sbx-<name>`, ports 28000 (api), 25432 (db), 23000 (ui) on 127.0.0.1,
token auth, and its own vault key and admin token in `.state/<name>/` (0600, gitignored).
Needs `podman compose` (or podman-compose) and Node 22+ on the host.

## Quickstart

```bash
dev/sandbox/sbx up        # first run builds localhost/ixora-sandbox-api:default (minutes)
dev/sandbox/sbx ixora secrets set ANTHROPIC_API_KEY && dev/sandbox/sbx restart
dev/sandbox/sbx ixora connections add --host <ibmi-host> --user <USER>
dev/sandbox/sbx ixora agents apply dev/sandbox/examples/system-status.yaml
dev/sandbox/sbx ixora agents bind system-status <user>@<system>
dev/sandbox/sbx ixora agents run system-status 'How busy is the system right now?'
```

`sbx ixora …` runs the host build of the CLI worktree (rebuilt when `src/` changes)
with `HOME=.state/<name>/home`, where instance `sandbox` points at the API with the
admin token. `sbx shell` opens the `cli` container instead (`sbx shell ixora …` runs
one command there): the same CLI built on Linux, examples under `/workspace/examples`.
The same container opens as a VS Code dev container from `dev/sandbox/.devcontainer/`.

The two-profile example binds each slot separately; bind `jobs` to a user without
`*JOBCTL` to see the missing authority and its fix:

```bash
dev/sandbox/sbx ixora agents apply dev/sandbox/examples/system-triage
dev/sandbox/sbx ixora agents bind system-triage inspect=<connection> jobs=<connection>
```

## Day to day

| Change | Then |
|---|---|
| Python code in the ixora worktree (mounted read-only at `/app`) | `sbx restart` |
| `Dockerfile` or `requirements*.txt` | `sbx up` (rebuilds the image) |
| CLI code | nothing for `sbx ixora`; `sbx restart` for the container |
| API settings such as `IXORA_MODELS` in `.state/<name>/api.env` | `sbx up` |

`sbx status` shows the wiring, `sbx logs -f api` follows the API, `sbx up --ui`
adds the UI (`SBX_UI_IMAGE`, default `ghcr.io/ibmi-agi/ixora-ui:latest`; enter the
API URL and the token from `.state/<name>/admin-token` in its settings).

## Other worktrees

```bash
SBX_API_PORT=28100 SBX_DB_PORT=25532 SBX_UI_PORT=23100 \
  dev/sandbox/sbx --name pr42 up --ixora ../ixora-pr42 --cli ../ixora-cli-pr42
dev/sandbox/sbx --name pr42 ixora agents list
```

Without `--cli`, the CLI is the same-named ixora-cli worktree, else the ixora-cli
checkout beside ixora. Paths and ports are remembered per name; ports are fixed
when a name is first brought up. The Podman VM fits one or two sandboxes at a time.
`IXORA_SANDBOX_IMAGE=<image> sbx up` skips the build and runs the source on that image.

## Stop

`sbx down` removes the containers and keeps data, connections, and state.
`sbx reset` also removes the volumes, the image, and `.state/<name>/`.
