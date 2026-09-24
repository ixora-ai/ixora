# Dev sandbox

`dev/sandbox/sbx` runs an ixora worktree (the API) and an ixora-cli worktree (the CLI) together on Podman, isolated from `~/.ixora` and the real `ixora` stack:

- compose project `ixora-sbx-<name>`, with its own containers, volumes, and network;
- ports on 127.0.0.1: 28000 (API), 25432 (Postgres), 23000 (UI);
- token auth (`IXORA_AUTH=token`);
- its own vault key and `admin` sign-in key in `.state/<name>/` (mode 0600, gitignored).

The host needs `podman compose` (or `podman-compose`) and Node 22 or later.

## Quickstart

1. Start the sandbox. The first run builds `localhost/ixora-sandbox-api:default`, which takes several minutes.

   ```bash
   dev/sandbox/sbx up
   ```

2. Store a model key (you type it at the prompt), then restart so the API reads it:

   ```bash
   dev/sandbox/sbx ixora secrets set ANTHROPIC_API_KEY && dev/sandbox/sbx restart
   ```

3. Add an IBM i connection. Your first connection becomes your default.

   ```bash
   dev/sandbox/sbx ixora connections add --host <ibmi-host> --user <USER>
   ```

4. Apply and run an example agent:

   ```bash
   dev/sandbox/sbx ixora agents apply dev/sandbox/workspace/agents/system-status.yaml
   dev/sandbox/sbx ixora agents run system-status 'How busy is the system right now?'
   ```

## Default connection and bindings

Your default connection runs the agents you apply, and the built-in ones, without a bind. `sbx ixora connections default` shows or changes it.

Bind a slot when other users run the agent, when it needs a service profile rather than yours, or before you schedule it. Schedules use bindings only.

```bash
dev/sandbox/sbx ixora agents bind system-status <connection>
```

The two-profile example runs both slots on your default until you bind them. Bind each slot to its own connection to give it its own profile. Bound to a user without `*JOBCTL`, the `jobs` slot reports the missing authority and its fix.

```bash
dev/sandbox/sbx ixora agents apply dev/sandbox/workspace/agents/system-triage
dev/sandbox/sbx ixora agents bind system-triage inspect=<connection> jobs=<connection>
```

## Two ways to run the CLI

| Command | Runs |
|---|---|
| `sbx ixora <args>` | The host build of the CLI worktree, rebuilt when `src/` changes, with `HOME=.state/<name>/home`. Instance `sandbox` points at the API with the admin sign-in key. |
| `sbx shell` | Bash in the `cli` container: the same CLI built on Linux, with the example agents at `/workspace/examples`. `sbx shell ixora <args>` runs one command there. |

The `cli` container also opens as a VS Code dev container from `dev/sandbox/.devcontainer/`.

## Build agents with a coding assistant

`dev/sandbox/sbx workspace` creates a workbench beside the repos, `../ixora-workbench`:

- a git folder with the example agents in `agents/`;
- the `build-ibmi-agent` and `use-ixora` skills, installed for Claude Code and IBM Bob;
- `bin/ixora`, pointed at this sandbox.

Open it with `./start` (Claude Code), `./start bob` (Bob Shell), or open the folder in the Bob IDE. The workbench README covers the build loop; its template is [`workspace/README.md`](workspace/README.md).

## Commands

| Command | Does |
|---|---|
| `sbx up [--ixora DIR] [--cli DIR] [--ui]` | Build the API image if needed, start, and wait for health |
| `sbx restart` | Restart the API and CLI containers to pick up code edits |
| `sbx status` | Show the wiring and the containers |
| `sbx logs [args]` | `compose logs`, for example `sbx logs -f api` |
| `sbx ixora <args>` | Run the host CLI build against this sandbox |
| `sbx shell [command]` | Bash, or one command, in the `cli` container |
| `sbx workspace [DIR] [--agent AGENT]` | Create or refresh a workbench (default assistants `claude-code` and `bob`) |
| `sbx down` | Remove the containers; keep data, connections, and state |
| `sbx reset` | Also remove the volumes, the image, and `.state/<name>/` |

Put `--name <name>` before the command to pick a sandbox, as in `sbx --name pr42 status`. The default is `$SBX_NAME`, else `default`.

## Day to day

| Change | Then |
|---|---|
| Python in the ixora worktree (mounted read-only at `/app`) | `sbx restart` |
| `Dockerfile` or `requirements*.txt` | `sbx up` (rebuilds the image) |
| CLI code | Nothing for `sbx ixora`; `sbx restart` for the container |
| API settings, such as `IXORA_MODELS`, in `.state/<name>/api.env` | `sbx up` |

`sbx up --ui` adds the web UI from `SBX_UI_IMAGE` (default `ghcr.io/ibmi-agi/ixora-ui:latest`). Open it signed in:

```bash
dev/sandbox/sbx ixora ui --ui-url http://localhost:23000
```

## Other worktrees

```bash
SBX_API_PORT=28100 SBX_DB_PORT=25532 SBX_UI_PORT=23100 \
  dev/sandbox/sbx --name pr42 up --ixora ../ixora-pr42 --cli ../ixora-cli-pr42
dev/sandbox/sbx --name pr42 ixora agents list
```

- Without `--cli`, the CLI is the ixora-cli worktree with the same name, else the ixora-cli checkout beside ixora.
- Paths and ports are remembered per name. Ports are fixed the first time a name comes up.
- The Podman VM fits one or two sandboxes at a time.
- `IXORA_SANDBOX_IMAGE=<image> sbx up` skips the build and runs the mounted source on that image.
