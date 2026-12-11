<!-- Rendered by `sbx workspace` from dev/sandbox/workspace/ in the ixora repo. -->
# Ixora agent workbench: sandbox '@NAME@'

A git workspace for building ixora agents with a coding assistant, the `build-ixora-agent` skill, `ixora/v3` manifests, and the in-development CLI. Everything here applies to dev sandbox '@NAME@' (@API_URL@), never to your real ixora instance.

## Start

```bash
./start              # Claude Code here, with bin/ first on PATH (`ixora` = the sandbox)
./start --dry-run    # print what it would launch, then exit
. ./env.sh           # the same `ixora` in your own shell (or use direnv with .envrc)
```

- `./start bob` opens IBM Bob Shell the same way. `./start codex`, or any other command, works too.
- For the Bob IDE, open this folder in it (`open -a 'IBM Bob' .`). `.vscode/settings.json` puts `bin/` first on PATH in its terminals, and Bob reads `AGENTS.md` and `.bob/skills/`.
- `start` warns when a personal skill (`~/.claude/skills/<name>` or `~/.bob/skills/<name>`) differs from the workbench's copy and would hide it.

## First use

The sandbox needs a model key and your IBM i sign-on once. Type the secrets at the prompts:

```bash
ixora models providers add anthropic
ixora connections add acmedev --type ibmi --host <ibmi-host> --user <USER>
```

## Example agents

`agents/system-status.yaml` (one file, one IBM i source) and `agents/system-triage/` (a folder with two IBM i sources) work on any IBM i 7.4 or later. Their sources run on the connection `acmedev`; `--connection <source>=<name>` at apply names another. Apply asks you to confirm that the agent lends your personal connection to everyone who may run it:

```bash
ixora agents apply agents/system-status.yaml
ixora agents run system-status 'How busy is the system right now?'
```

## Build loop

Ask for an agent, for example "build an agent that lists jobs waiting on messages". The skill:

1. explores the IBM i with `ixora explore -c <connection>`;
2. writes `agents/<id>/agent.yaml` (or `agents/<id>.yaml`);
3. shows `ixora agents diff agents/<id>`;
4. applies it once you agree;
5. runs it with `ixora agents run <id> '<question>'`.

Commit `agents/` before an apply so the version records `main@<commit>`. `ixora agents versions <id>` lists the versions.

## Refresh the skills

After editing `@CLI_DIR@/plugins/use-ixora/skills/`, re-run:

```bash
'@SBX@' --name @NAME@ workspace '@WORKBENCH@'
```

It installs for `claude-code` and `bob` by default; add `--agent cursor` and so on for others. To refresh the skills alone, run `bin/ixora skills update --yes --agent claude-code bob` (always name the agents).

A re-run:

- regenerates `bin/`, `start`, and `env.sh`;
- updates `README.md`, `CLAUDE.md`, and `.claude/settings.json` unless you edited them, and names each edited one it keeps (delete it to get the template's version);
- commits those three, when git tracked them unchanged, as `workbench: refresh`, and leaves your own changes, staged or not, as they are;
- leaves `agents/` alone.

## The sandbox behind it

`bin/ixora` runs `sbx --name @NAME@ ixora`: the CLI worktree `@CLI_DIR@`, rebuilt when its source changes, against the sandbox's API. Start, restart, and inspect the sandbox with `sbx`; see `@SBX_DIR@/README.md`. For another sandbox, run `sbx --name pr42 up`, then `sbx --name pr42 workspace`, which makes `ixora-workbench-pr42`.

## Throw it away

`rm -rf '@WORKBENCH@'`. Applied agents stay in the sandbox; `ixora agents delete <id>` archives one. `sbx reset` wipes the sandbox, not this folder.
