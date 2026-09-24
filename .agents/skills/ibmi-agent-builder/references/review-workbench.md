# Review the workbench

A consistency sweep over a scaffolded workbench: every agent registered and given quick prompts, every tool file valid and used, the env template in sync with the code, lint clean, and every agent answering live. Rerun it whenever the workbench has drifted.

## What to fix and what to flag

Fix in place without asking:

- An agent file (`agents/<slug>.py` defining an `Agent`) that `app/main.py` does not import or list in `agents=[...]`: add the import and the list entry.
- A registered agent with no `chat.quick_prompts` entry in `app/agentos.yaml`: draft two or three prompts from its instructions and tell the user to refine them.
- A quick-prompts key that is not a registered agent id: remove it.
- A variable in `example.env` that no code reads: remove it, unless a comment marks it optional.
- A variable the code reads (`getenv`, `os.environ`) with no `example.env` entry: add one with a comment.
- A stale path in `README.md` or `agents/tools/ibmi_cli/README.md`: correct it.

Flag for the user instead:

- Changes to an agent's instructions, tools, or model (that is [improve-agent.md](improve-agent.md) or [extend-agent.md](extend-agent.md) work).
- A tool file that fails validation: report the validator output.
- A tool file no agent's instructions mention: possibly dead, so flag it rather than delete it.
- Dependency changes, and anything in `db/`, `compose.yaml`, the `Dockerfile`, or the vendored `agents/tools/ibmi_cli/`.
- An agent that errors live.

## Inventory

Read before fixing: the agent files on disk (ignore `agents/tools/`), what `app/main.py` registers, the keys under `chat.quick_prompts`, each `tools/*.yaml` and which agents' instructions name its tools, and the variables the code reads compared with `example.env`. Also check that tool names are unique across `tools/*.yaml`: the files share one namespace, and a later file silently overrides a same-named tool.

## Static checks

```bash
./scripts/format.sh      # ruff format and import order; changes files
./scripts/validate.sh    # ruff check, mypy, and validate_tools.py; reports only
```

Report `validate.sh` failures verbatim; they usually point at real bugs.

## Live check

Confirm the running API serves this workbench's agents:

```bash
agno-cli agent list --json id,name
```

A mismatch with `agents=[...]` means another stack holds the port or the API needs `docker compose restart agentos-api`.

Run one quick prompt per agent (`agno-cli agent run <slug> '<prompt>'`, resuming any pause with `agno-cli agent continue <slug> <run_id> --confirm` after reading its arguments) and spot-check a trace. The check passes when the run returns content without errors. Answer quality is out of scope here: note weak answers and recommend [improve-agent.md](improve-agent.md).

## Report

If nothing was fixed or flagged, say that the workbench is consistent and every agent answered. Otherwise report three blocks:

- **Fixed**: one line per change, with the file.
- **Needs your call**: flagged items by severity, each with the file and a recommended action.
- **Diff**: `git diff --stat` and a suggested commit message (`chore: review workbench`).
