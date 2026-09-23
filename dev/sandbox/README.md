# Dev sandbox

Runs an ixora worktree (API) and an ixora-cli worktree (CLI) together on Podman,
isolated from `~/.ixora` and the real `ixora` stack: compose project
`ixora-sbx-<name>`, ports 28000 (api), 25432 (db), 23000 (ui) on 127.0.0.1,
token auth, and its own vault key and admin sign-in key in `.state/<name>/` (0600,
gitignored).
Needs `podman compose` (or podman-compose) and Node 22+ on the host.

## Quickstart

```bash
dev/sandbox/sbx up        # first run builds localhost/ixora-sandbox-api:default (minutes)
dev/sandbox/sbx ixora secrets set ANTHROPIC_API_KEY && dev/sandbox/sbx restart
dev/sandbox/sbx ixora connections add --host <ibmi-host> --user <USER>   # your default
dev/sandbox/sbx ixora agents apply dev/sandbox/workspace/agents/system-status.yaml
dev/sandbox/sbx ixora agents run system-status 'How busy is the system right now?'
```

Your first connection is your default: the agents you apply, and the ones shipped
with the instance, run on it without a bind (`sbx ixora connections default` shows
or changes it). Bind a slot when other users run the agent, when it needs a service
profile rather than yours, or before you schedule it — schedules use bindings only:

```bash
dev/sandbox/sbx ixora agents bind system-status <user>@<system>
```

`sbx ixora …` runs the host build of the CLI worktree (rebuilt when `src/` changes)
with `HOME=.state/<name>/home`, where instance `sandbox` points at the API with the
admin sign-in key. `sbx shell` opens the `cli` container instead (`sbx shell ixora …` runs
one command there): the same CLI built on Linux, the example agents under `/workspace/examples`.
The same container opens as a VS Code dev container from `dev/sandbox/.devcontainer/`.

The two-profile example runs both slots on your default until you bind them. Bind
each slot to its own connection to give it its own profile; `jobs` bound to a user
without `*JOBCTL` shows the missing authority and its fix:

```bash
dev/sandbox/sbx ixora agents apply dev/sandbox/workspace/agents/system-triage
dev/sandbox/sbx ixora agents bind system-triage inspect=<connection> jobs=<connection>
```

## Build agents with a coding assistant

`dev/sandbox/sbx workspace` makes a workbench beside the repos (`../ixora-workbench`):
a git folder with the example agents in `agents/`, the `build-ibmi-agent` and
`use-ixora` skills installed for Claude Code and IBM Bob, and `bin/ixora` pointed at
this sandbox. Open it with `./start` (Claude Code), `./start bob` (Bob Shell), or open the
folder in the Bob IDE. Its README covers the build loop.

## Day to day

| Change | Then |
|---|---|
| Python code in the ixora worktree (mounted read-only at `/app`) | `sbx restart` |
| `Dockerfile` or `requirements*.txt` | `sbx up` (rebuilds the image) |
| CLI code | nothing for `sbx ixora`; `sbx restart` for the container |
| API settings such as `IXORA_MODELS` in `.state/<name>/api.env` | `sbx up` |

`sbx status` shows the wiring, `sbx logs -f api` follows the API, `sbx up --ui`
adds the UI (`SBX_UI_IMAGE`, default `ghcr.io/ibmi-agi/ixora-ui:latest`); open it
signed in with `sbx ixora ui --ui-url http://localhost:23000`.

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
