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

2. Add a model provider (you type its key at the prompt). It applies with no restart:

   ```bash
   dev/sandbox/sbx ixora models providers add anthropic
   ```

3. Add an IBM i connection named `acmedev`, the name the example agents use. You type the password at the prompt and confirm the certificate.

   ```bash
   dev/sandbox/sbx ixora connections add acmedev --type ibmi --host <ibmi-host> --user <USER>
   ```

4. Apply and run an example agent. Apply asks you to confirm that the agent lends your personal connection `acmedev` to everyone who may run it; `--yes` confirms without the prompt.

   ```bash
   dev/sandbox/sbx ixora agents apply dev/sandbox/workspace/agents/system-status.yaml
   dev/sandbox/sbx ixora agents run system-status 'How busy is the system right now?'
   ```

## Sources and connections

Each example declares its IBM i sources in its manifest, and each source names the stored connection it runs on. Every run, scheduled runs and other users' runs included, uses that connection. To run a source on another connection, name it when you apply:

```bash
dev/sandbox/sbx ixora agents apply dev/sandbox/workspace/agents/system-status.yaml --connection system=<connection>
```

The two-source example runs `inspect` and `jobs` on `acmedev` until you name a connection for each. Give each its own connection to give it its own user profile. Apply reports what a source's user profile lacks of the authority its `requires` declares, with the fix; on a user without `*JOBCTL`, the `jobs` source reports that missing authority.

```bash
dev/sandbox/sbx ixora agents apply dev/sandbox/workspace/agents/system-triage \
  --connection inspect=<connection> --connection jobs=<connection>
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
- the `build-ixora-agent` and `use-ixora` skills, installed for Claude Code and IBM Bob;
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

`sbx up --ui` adds the web UI from `SBX_UI_IMAGE` (default `ghcr.io/ixora-ai/ixora-ui:latest`). Open it signed in:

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
