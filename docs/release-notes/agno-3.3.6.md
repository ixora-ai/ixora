# Ixora on agno 3.3.6

Ixora runs on agno 3.3.6. This note describes what a user or an operator notices. There is nothing to migrate by hand.

## What changed

### Tasks continue after an approval

A Company Task whose run waits for an approval continues by itself once the approval is decided. Before, the run stayed paused until someone continued it.

### Teams over MCP ask for approvals and run as tasks

`run_team`, and a published tool that runs a team, now do what `run_agent` does:

- When a call of the team or of one of its members waits for approval, a client that can ask its user shows the question, with the whole statement. The run continues with the answer.
- A client that supports MCP Tasks gets a background run of a team as a task.

A run that waits for an admin's approval is never put to the client.

### A blank required input is refused

When a paused tool call asks a person for a required value and the answer is blank, the call is refused and does not run. The agent is told which input was blank.

### Component configs hold no database credentials

`GET /components/{id}/configs` leaves the database connection out for every reader, the owner and admins included. A new config stores a reference to the database in place of its connection. The literal credentials in an agent's sources read as before: whole for the owner and admins, `***` for anyone else.

### The decision trail

A service account's request to an agno route has the row agno writes. There is still one row for each request.

## What Ixora refuses

agno 3.3.6 has new routes and options that change who can do what. Ixora keeps its earlier rules:

| Request | Answer |
|---|---|
| `POST /approvals/{id}/resolve` with `tool_args`, which changes the arguments of the approved call | `400 tool_args_not_editable` |
| `PATCH /service-accounts/{id}`, and every write under `/service-accounts/{id}/tokens` | `403 service_account_write_refused` |
| `POST /eval-suites` with a judge model outside the instance catalog | `400 model_not_in_catalog` |

## The database

The first boot adds columns to `ai.agno_service_accounts` and creates `ai.agno_service_account_tokens`, which stays empty. Existing service accounts and their tokens keep working.
