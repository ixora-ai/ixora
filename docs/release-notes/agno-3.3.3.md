# Ixora on agno 3.3.3

Ixora runs on agno 3.3.3. This note describes what Ixora does on this version: the scheduler's service account, the Company and Ixora Assistant changes, schedule retries, MCP runs and the Slack bots. agno 3.3.3 has one table that Ixora never creates, `ai.agno_company_goals_declarations`, because it holds Goals declared in code and Ixora declares none.

## What changed

### The scheduler runs as a service account

agno's scheduler sends each scheduled request as a service account. Ixora declares that account itself: it is named `scheduler-worker` and holds the role `scheduler`. agno creates the account at startup, and the boot creates the role from a locked template.

The `scheduler` role holds agno's scheduler scopes and read and run on Ixora Assistant, so a schedule can run Ixora Assistant. It does not hold Platform Builder's scopes, because agno refuses a schedule on Platform Builder. A scheduled run still runs as the schedule's owner: the owner's scopes decide what the run may do.

Nobody changes the account or the role through the API:

- `ixora service-accounts list` shows `scheduler-worker` marked as a system account.
- Minting an account named `scheduler-worker`, giving it another role, rotating its token or revoking it is refused with `403 system_service_account`.
- Giving the `scheduler` role to a person or to another service account is refused with `409 role_reserved`.

The decision log has two rows for a scheduled request: agno's row for the dispatch, with `sa:scheduler-worker` as the principal, and the row for the schedule's owner. A request agno refuses at the dispatch has agno's row alone.

When the account is not active, agno refuses every schedule and Routine. The API then logs an error at startup that says why and how to fix it. It also logs an error when the `scheduler` role does not hold the scopes it ships with; `ixora roles reset scheduler` restores them.

### Company

- **Editing a Source.** agno adds `PATCH /company/sources/{source_id}`, which changes a Source's reference or settings in place. It follows the same rules as adding a Source: only the Goal's owner or an admin edits a Source, and only an admin edits a Source read from the API server's disk or moves a Source onto the disk.
- **GitHub and Slack Sources.** agno adds the Source types `github` and `slack`. Only an admin adds, edits or restores one, because a GitHub Source can name any environment variable of the API process as its token, and a Slack Source reads any channel one of the instance's Slack bots is in. A member gets `403 not_owner` with the message "Only an admin may add, edit or restore a GitHub or Slack Source."
- **Attention items and counts.** agno adds `GET /company/attention/items` and `GET /company/attention/counts`. Each needs `tasks:read`, which members hold.
- **Routines run as their owner.** agno can bind a Routine to a service account. Ixora refuses that for everyone: a Routine create, update or `POST /company/setup` Routine that sets `service_account` answers `422 routine_service_account`.
- **Task questions.** A Mini Agent Task run can end with a question for a person. The Task then waits in review, and the person answers it by moving the Task back to Ready. Only the Task's owner or an admin answers it.
- **Routine skills.** A Routine can list the built-in skills `scan-sources` and `propose-task` in `skills`, in the order they apply. agno adds each skill's instructions to the Routine's own: `scan-sources` reads the Goal's Sources and collects evidence, and `propose-task` proposes a Backlog Task when that evidence calls for one. A Routine needs instructions, a template or at least one skill. The CLI takes them with `ixora company routines create --skill <name>`, and `ixora company apply` reads `skills` on a setup Routine.
- **Archiving a Goal takes its Routines.** Archiving a Goal archives its Routines, whoever owns them, and restoring the Goal brings them back and links them to it again. A scheduled Routine comes back paused, and its owner, or an admin, resumes it. An on-demand Routine comes back as it was. A Routine someone archived before the Goal stays archived. The archive is refused with `409` while one of the Goal's Routines is running. Ixora checks only the Goal's owner for this, so a member who archives their own Goal also archives an admin's Routine in it.
- **Back to Backlog.** A Task moved back to Backlog loses its acceptance and keeps its executor, as the one it suggests. Earlier review replies stay with the Task, so the next accepted attempt starts with them.
- **No Company notes routes.** agno has no `GET /company/notes` route, and the CLI has no `ixora company notes` command. Ixora Assistant's notes are in each person's notebook (see below).

### Ixora Assistant

- **A notebook per person.** Ixora Assistant keeps notes in a notebook for each person. A run reads and writes only the notebook of the person it runs for: the signed-in user, a Slack member, a service account, or a schedule's owner. A member reads their own notebook with `ixora filesystems` or on the Filesystem page of os.agno.com, where it is listed as `assistant/notes`, and sees only their own notes. An admin's file listing and search show every person's notes, and reading one note, the admin's own included, needs `GET /filesystem/content` with that person's `user_id`. `ixora filesystems read` sends no `user_id`, so for an admin it cannot open a note in the notebook.
- **"Remember this."** Ixora Assistant keeps a personal detail, such as a preference, in the person's own notebook, and other things, such as a fact or a link, in a note. A standing rule for the company goes to `wiki/rules.md` through `save_company_page`, which only an admin may confirm.
- **Running a Routine from the chat.** Ixora Assistant has a `run_routine` tool. Only the Routine's owner or an admin runs it, as over REST. Each call is recorded in the decision log as `POST /company/routines/<id>/trigger [Ixora Assistant]`, with the person as the actor, and a call refused for a missing scope or for another person's Routine is recorded too.

### Schedules

agno calls a schedule's cron expression `cron`. The CLI sends `cron`, and the schedule API returns it under `cron`. The API still accepts `cron_expr` and returns it beside `cron`.

A schedule's retries (`max_retries`) never repeat a run the instance already started. When the scheduler cannot read the result of a run it started (a polling timeout or a polling error), the attempt fails without a retry, so an IBM i agent does not run twice. A refused request and a run that ends in an error are still retried.

### MCP

- **A run outlives its call.** When an MCP client times out or disconnects during `run_agent`, `run_team`, `run_workflow` or `continue_run`, agno keeps the run going to its end and stores it. An abandoned run of an IBM i agent therefore still makes its IBM i tool calls, under the caller's authority, and a write that needs approval still pauses. Read the result with `get_session_runs` and stop the run with `cancel_run`. A client with a short timeout should start the work with `run_agent_async` or `run_team_async`; starting it again after a timeout runs it twice.
- **Paused results.** `get_run_result` opens a paused run's `content` with agno's paused notice. The notice names each tool call the run waits for, says that the call has not been made yet, and gives the exact `continue_run` call.
- **Run results.** `get_run_result` returns agno's public run payload, the same one agno's run routes send. A tool call's `resume_state`, which holds the server's state for a call that paused partway, stays in storage and never reaches the client.

### Slack

- **Thread follow-ups.** A bot added with `ixora interfaces add slack --thread-follow-ups` follows the threads where it was mentioned or has posted. For an untagged reply there, agno quotes the thread's opening message and its recent replies to the run and gives the run a `skip_reply` tool, so the agent answers a reply meant for it and stays silent on the rest. A skipped turn is stored as a run with one `skip_reply` call. Every bot does this, a manifest agent's included. The option is off by default, and the Slack app then needs a message event and history scope ([interfaces.md](../interfaces.md#thread-follow-ups)).
- **Background results in the thread.** When Ixora Assistant starts a background run from a Slack thread, its bot posts the outcome in that thread when the run ends: up to about 700 characters of a completed run's answer, or a fixed sentence for a run that failed or paused. Before it posts, agno checks that the Slack message that asked for the run was sent by the person the run is for, and that their role still lets them run the agent or team ([interfaces.md](../interfaces.md#ixora-assistant-results-in-the-thread)). The bot posts outside a run, so Ixora writes no `slack.run` line for it.
- **Linked messages.** When a message links to, or forwards, up to three messages from the same conversation, agno quotes them to the run. The bot reads them with its token, so it needs the history scope of that conversation's type. A link into another conversation stays a plain link.
