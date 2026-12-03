# Set up the workbench

Scaffold the workbench into the user's folder, bring it up, and confirm the reference agent answers from the live IBM i. The first image build takes a few minutes.

## Before you start

- Confirm the target folder when it is ambiguous. The files land in the current folder, so an empty folder is best.
- Check that compose works (`docker compose version` or `podman compose version`) and that `agno-cli` is on `PATH`.
- Check that the `ibmi` CLI reaches a system: `ibmi system list`, then `ibmi schemas`. If no system is configured, the user adds one with `ibmi system add <name> --host <host> --user <USER>`; leave the password to them, but make sure it ends up stored or referenced as `${VAR}` in the config (see the password gotcha in SKILL.md). The API container mounts the host's `~/.ibmi/`, so the same systems work inside the workbench.

## Scaffold

```bash
python <skill-dir>/scripts/scaffold.py .
```

`<skill-dir>` is this skill's directory. The script copies `scaffold/` into the target, creates `.env` from `example.env` when it is missing, and prints next steps. It refuses to run when `app/main.py` already exists; in that case a workbench is already there, so continue with the user's request.

## Configure `.env`

The default model is set in `app/settings.py`; its provider's key is required (`ANTHROPIC_API_KEY` for the shipped default). To use OpenAI instead, set `WORKBENCH_MODEL=openai:<model-id>` and `OPENAI_API_KEY`. Set `IBMI_SYSTEM=<name>` to pin one of the `ibmi` CLI's systems; otherwise the CLI default is used.

Ask the user for keys they have not given you, and do not echo secrets back.

## Start and connect

```bash
docker compose up -d
until curl -sSf http://localhost:8000/health >/dev/null 2>&1; do sleep 2; done

agno-cli config add ibmi-workbench --url http://localhost:8000
agno-cli config use ibmi-workbench
```

If port 8000 or 5432 is taken (another AgentOS, for example), set `WORKBENCH_PORT` or `WORKBENCH_DB_PORT` in `.env`, run `docker compose up -d` again, and use the new port everywhere.

## Smoke test

```bash
agno-cli agent list --json id,name
agno-cli agent run ibmi-explorer 'What schemas (libraries) are on this system?'
```

A call to `validate_and_run_sql` or `run_cl` pauses the run for confirmation, and `agno-cli` prints the command to resume it:

```bash
agno-cli agent continue ibmi-explorer <run_id> --confirm
```

Then check which tools fired:

```bash
agno-cli trace list --agent-id ibmi-explorer --limit 3
agno-cli trace get <trace_id>
```

The workbench works when `/health` answers, `ibmi-explorer` is listed, and the answer names real libraries with `list_schemas` or `validate_and_run_sql` spans in the trace.

## When it fails

| Symptom | Check |
|---|---|
| Image build fails installing `@ibm/ibmi-cli` | Network, or bump `IBMI_CLI_VERSION` in the `Dockerfile` to a published version (`npm view @ibm/ibmi-cli versions`) |
| API exits or returns 5xx | `docker compose logs agentos-api --since 2m`: import errors, a missing model key |
| Agent answers but cannot reach IBM i | `docker compose exec agentos-api ibmi system list`. No systems means the `~/.ibmi` mount is empty; "No password configured" means the system has no stored or `${VAR}` password; a `localhost` host needs `host.docker.internal` |
| `ibmi-explorer` missing from `agent list` | `agno-cli config show` points at the wrong URL, or another stack holds the port |

## Hand off

Tell the user the workbench URL (`http://localhost:8000`, or the port they chose), the `agno-cli` context (`ibmi-workbench`), and the reference agent (`ibmi-explorer`). The AgentOS chat UI at os.agno.com can connect to the same URL. Then continue with what they asked for, usually [create-agent.md](create-agent.md).
