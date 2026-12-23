# Ixora on agno 3.3.5

Ixora runs on agno 3.3.5. This note describes what changes for MCP clients and at the first boot. There is nothing to migrate by hand.

## What changed

### One run tool with a background option

`run_agent` and `run_team` take a `background` parameter.

- **`background=true`, the default.** The run goes on in the background. The call returns the result when the run ends within about 20 seconds. Otherwise it returns status `RUNNING` with the `run_id`, the `session_id` and the `agent_id` or `team_id`.
- **`background=false`.** The call waits until the run ends. Use it in a workflow that needs the result in one call, from a client whose timeout is long enough.

`get_run` returns the result of a run. It takes the three ids, waits about 20 seconds for a run that is still going, and then says so. It needs the read and the run scope of the run's kind.

The four async tools are gone. There is no alias.

| Was | Is now |
|---|---|
| `run_agent_async` | `run_agent` |
| `run_team_async` | `run_team` |
| `get_run_status`, `get_run_result` | `get_run`, with `agent_id` or `team_id` in place of `component_type` and `component_id` |

`run_agent` and `run_team` no longer take `user_id`. With sign-in on, agno replaced it with the caller's identity anyway.

`run_workflow` is unchanged and waits until the workflow ends.

### Continuing a paused run

- `continue_run` works on a background run. It also returns within about 20 seconds, with the result or with status `RUNNING`.
- When a client sends the same `continue_run` twice, both calls get the result of the first one, or the second is refused. The approved call runs once.
- A `continue_run` on a background run that sends no requirements answers `run_needs_answers`, and the run stays paused.

### Approval prompts and tasks

- **Approval prompts.** A client that can ask its user (MCP elicitation) shows the question when an agent's run pauses during the call. The prompt holds the tool name and all of its arguments, so Ixora does not cut a long SQL statement. The client decides how much it shows: Claude Code folds a long prompt. A client that cannot ask gets status `PAUSED` with the requirements, as before.
- **MCP Tasks.** A client that supports MCP Tasks gets a background run of an agent as a task, and follows it by itself. Pass `background=false` to get an ordinary call.

agno has both for agents only. A team's run is always an ordinary call, and a team that pauses returns `PAUSED`.

### Background runs and restarts

A background run from an MCP client is on the durable queue, as a REST run with `background=true` is. When the API stops in the middle of one, the run ends with status `ERROR`. The async tools left such a run as `RUNNING` for good.

A paused run holds its session: another background run in that session waits until the paused run is answered or cancelled. Omit `session_id` to start a new session.

With `IXORA_DURABLE_QUEUE` off, a background run stays in the API process, and one that a restart interrupts still reads `RUNNING`.

### The database

The boot adds an index to the Findings table of a database that has one. agno 3.3.5 counts a Goal's unacknowledged Findings with it, and creates it only on a new table.

## After the upgrade

- Update a Langflow flow, a script or an agent instruction that names one of the four async tools.
- Install the CLI release that ships with this upgrade: `ixora mcp add langflow` prints the new tool names.
