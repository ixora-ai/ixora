<!-- Rendered by `sbx workspace` from dev/sandbox/workspace/ in the ixora repo. -->
# Ixora agent workbench: sandbox '@NAME@'

A git workspace for building ixora agents with a coding assistant, the
`build-ibmi-agent` skill, manifest v2, and the in-development CLI. Everything
applies to dev sandbox '@NAME@' (@API_URL@), never to your real ixora stack.

## Start

```bash
./start              # Claude Code here, with bin/ first on PATH (`ixora` = the sandbox)
./start --dry-run    # print what it would launch, then exit
. ./env.sh           # or direnv (.envrc): the same `ixora` in your own shell
```

`./start bob` opens IBM Bob Shell the same way (`./start codex`, or any command, works too).
For the Bob IDE, open this folder in it (`open -a 'IBM Bob' .`): `.vscode/settings.json`
puts `bin/` first on PATH in its terminals, and Bob reads `AGENTS.md` and `.bob/skills/`.
`start` warns when a personal `~/.claude/skills/<name>` or `~/.bob/skills/<name>` would
hide the workbench's copy. The sandbox needs a
model key and your IBM i sign-on once; type the secrets at the prompts:
`ixora secrets set ANTHROPIC_API_KEY && '@SBX@' --name @NAME@ restart`, then
`ixora connections add --host <ibmi-host> --user <USER>`.

## Example agents

`agents/system-status.yaml` (one file, one implicit profile) and `agents/system-triage/`
(a folder with two profile slots) work on any IBM i 7.4+:
`ixora agents apply agents/system-status.yaml`, then
`ixora agents run system-status 'How busy is the system right now?'`.

## Build loop

Ask for an agent ("build an agent that lists jobs waiting on messages"). The skill
explores IBM i with `ixora explore -c <connection>`, writes `agents/<id>/agent.yaml`
(or `agents/<id>.yaml`), shows `ixora agents diff agents/<id>`, applies once you
agree, and runs it with `ixora agents run <id> '<question>'`. Commit `agents/`
before an apply so the version records `main@<commit>`; `ixora agents versions <id>`
lists them.

## Refresh the skills

After editing `@CLI_DIR@/plugins/use-ixora/skills/`, re-run
`'@SBX@' --name @NAME@ workspace '@WORKBENCH@'` (default assistants: `claude-code` and `bob`;
add `--agent cursor` and so on for others), or for the skills alone `bin/ixora skills update --yes --agent
claude-code bob` (always name the agents). A re-run regenerates `bin/`, `start`, and `env.sh`,
brings README.md, CLAUDE.md, and `.claude/settings.json` up to date unless you have edited
them, and leaves `agents/` alone. It names each edited one it keeps; delete it to get the
template's version. When it updates one of them that git tracked unchanged, it commits those
files alone as `workbench: refresh`; your own changes, staged or not, stay as they are.

## The sandbox behind it

`bin/ixora` runs `sbx --name @NAME@ ixora`: the CLI worktree `@CLI_DIR@`, rebuilt when
its source changes, against the API the sandbox serves. Start, restart, and inspect the
sandbox with `sbx`; see `@SBX_DIR@/README.md`. For another sandbox run
`sbx --name pr42 up`, then `sbx --name pr42 workspace` (makes `ixora-workbench-pr42`).

## Throw it away

`rm -rf '@WORKBENCH@'`. Applied agents stay in the sandbox (`ixora agents delete <id>`
archives one); `sbx reset` wipes the sandbox, not this folder.
