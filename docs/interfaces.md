# Interfaces

An interface lets people message an agent or team from a chat application. Slack is the one Ixora has. It is agno's Slack interface (`agno.os.interfaces.slack`), mounted once for each bot an admin stores.

## Slack bots

A bot is one Slack app that answers for one agent or team:

- a code-defined team, when a pack declares one (the instance ships none),
- a manifest agent (`ixora agents apply`), which runs its current published version,
- Ixora Assistant (team `superagent`), which needs a role for Slack members (`--default-role`).

Each bot has its own bot token and signing secret, stored in the vault as instance secrets (kinds `interface.slack.token` and `interface.slack.signing_secret`, named `<kind>:<id>`). The values are write-only.

| Do this | Route | CLI |
|---|---|---|
| Add or replace a bot | `PUT /interfaces/slack/{agent\|team}/{id}` with `{token, signing_secret, default_role?, reply_to_thread_after_mention?}` | `ixora interfaces add slack --agent <id>` |
| List bots and their status | `GET /interfaces` | `ixora interfaces list` |
| Remove a bot | `DELETE /interfaces/slack/{agent\|team}/{id}` | `ixora interfaces remove slack --agent <id>` |

The routes need `vault:read`, `vault:write` and `vault:delete`, which only admins hold.

**A bot applies on the next API restart.** agno mounts interfaces only when it builds the app. `GET /interfaces` reports each bot's `status`: `mounted`, `restart` (stored since the boot) or `skipped: <reason>` (its agent is gone, or a secret cannot be read). A skipped bot never stops the boot. A removed bot keeps answering until the restart.

A mounted bot has two routes, which are the Request URLs of the Slack app:

- `POST /slack/<id>/events` (Event Subscriptions)
- `POST /slack/<id>/interactions` (Interactivity)

## Who a Slack message runs as

- **The request.** The two routes take no Ixora token. agno verifies Slack's signature on every request (HMAC-SHA256 with the bot's signing secret, and a timestamp at most five minutes old) and answers 403 otherwise. Ixora's caller middleware lets through these two exact paths and nothing else under `/slack`.
- **The caller.** A Slack run has no caller. Its tool calls run on the connections the agent's sources name, as a scheduled run's do, and it cannot name another connection for the run. So the login of each source's connection decides what anyone who can message the bot can do. Run a bot's agent on a read-only login.
- **The user.** The run's `user_id` is the Slack member id (`U…`), so each member has their own sessions and memories.
- **Writes.** A confirmation-required tool pauses the run and shows Approve and Deny in the thread. The member who sent the message decides. The source connection's access and the login's authority still apply. This holds for an agent in approval mode `bypass` too.
- **Ixora Assistant.** `default_role` is the role agno checks a Slack member's permissions with. Ixora Assistant runs other agents and reads the Company, so its bot is refused without one (`422 default_role_required`). The role `scheduler` belongs to the scheduler's own service account and is refused as a default role (`409 role_reserved`).
- **`IXORA_AUTH=none`.** No bot is mounted. A run with no caller is `local`'s in that mode, so every Slack member would act as the admin `local`.

## What a Slack run skips

A Slack run starts inside the API process, not through the run routes. `interfaces/slack.py` covers what the HTTP middleware would have done:

- Each run and each continue is logged (`slack.run`, `slack.continue`) with the agent, the run id and the Slack member. The run itself is stored as any run is. There is no row in the decision trail.
- Each continue of a paused run (an Approve or Deny click, or a cancel) holds the same claim as a REST continue ([architecture.md](architecture.md)), so a click and `ixora agents continue` on one run cannot both execute its confirmed calls.
- A Slack run never runs under the `bypass` approval mode. Its confirmation-required tools pause, whatever the agent's mode or the instance default (`app/_approval_mode.py`). This holds in agno's durable queue worker too, where an Ixora Assistant turn and the background runs it starts execute: the mark travels on the authority agno saves with the ticket (`auth/context.py`). Only the member who sent the message can approve, deny or stop the run.
- The run guard does not run, so a source whose connection was removed or whose owner is disabled is refused at the tool call, not before the run starts.

## Set up a Slack app

1. Create a Slack app in your workspace. Turn on **Agents & AI Apps**. In **App Home**, turn on the Messages Tab and allow users to send messages. Give it the bot scopes `app_mentions:read`, `assistant:write`, `channels:read`, `chat:write` and `im:history`. Add `channels:history` for thread context in public channels (`groups:history` in private channels) and `users:read` for member names. The history scope also lets the bot read a message someone links from the same conversation (see [Linked messages](#linked-messages)).
2. Install it, then copy the Bot User OAuth Token and the Signing Secret.
3. Apply the agent on a read-only connection from a clone of [ixora-ai/ibmi-examples](https://github.com/ixora-ai/ibmi-examples), add the bot, and restart the API:

   ```bash
   ixora agents apply ibmi-agents/ibmi-agent --connection system=acmedev
   ixora interfaces add slack --agent ibmi-agent    # asks for the bot token and the signing secret
   ```

4. In the Slack app, set the Event Subscriptions Request URL to `https://<your-host>/slack/ibmi-agent/events` and subscribe to the bot events `app_mention`, `assistant_thread_started` and `message.im`. Set the Interactivity Request URL to `https://<your-host>/slack/ibmi-agent/interactions`.

Slack must reach the API over public HTTPS. In a channel, the bot answers messages that mention it; it always answers direct messages.

### Thread follow-ups

By default a bot in a channel answers only a message that mentions it. A bot added with `--thread-follow-ups` (`reply_to_thread_after_mention` on `PUT /interfaces/slack/{kind}/{target_id}`) also follows the threads where it was mentioned or has posted. The option is off unless it is given, and a change takes effect after a restart.

For an untagged reply in such a thread, agno gives the run the thread's opening message and its last eight replies, each cut to 800 characters, as quoted context. The run also gets a tool, `skip_reply`, that ends the turn without posting anything. The model decides: it answers a request to the agent, a correction or an answer to its own question, and calls `skip_reply` on a side conversation, thanks or a reply meant for someone else. A skipped turn is still stored as a completed run with one `skip_reply` call, so it appears in `ixora sessions` and `ixora traces`. A mention and a direct message are always answered, and an untagged reply with no text and no files is ignored. Each reply runs as its sender, as a mention does.

Every bot gets this behavior: a bot for a built-in agent or team, for a manifest agent, and for Ixora Assistant. The quoted messages of other members are stored in the replying member's run.

The Slack app then needs the bot invited to the conversation, and the message event and history scope for the conversation's type: `message.channels` with `channels:history` for a public channel, `message.groups` with `groups:history` for a private channel, or `message.mpim` with `mpim:history` for a group DM.

```bash
ixora interfaces add slack --agent ibmi-agent --thread-follow-ups
```

### Linked messages

When a message to a bot links to, or forwards, messages from the same conversation, agno quotes up to three of them to the run, each cut to 6,000 characters. The bot reads them with its own token, so it needs the history scope of that conversation's type (`channels:history`, `groups:history`, `mpim:history` or `im:history`). Without the scope, agno logs a warning and quotes nothing. A link into another conversation stays a plain link, so a member cannot make the bot read a channel the message did not come from. This applies to every bot, for a mention and a direct message as well as a follow-up.

### Ixora Assistant results in the thread

When Ixora Assistant starts a background run from a Slack thread, its bot posts the outcome in that thread when the run ends, as agno ships it. A completed run's post holds up to about 700 characters of its answer and says that the full result is in the run. A run that failed or paused gets a fixed sentence instead of its content. Before it posts, agno checks that the Slack message that asked for the run was sent by the person the run is for, and checks again with the bot's `default_role` that they may still run the agent or team; a person who lost that access gets nothing. The bot posts outside a run, so Ixora writes no `slack.run` line for it, and the run itself is stored as any run is.

A Company Task that Ixora Assistant started from a Slack thread is reported the same way, with the same checks: when an attempt ends, the bot posts its outcome (ready for review, needs your input, failed, stopped, done or cancelled) in that thread, once per attempt.

The Slack *toolkit* (`SLACK_TOKEN`, [toolkits.md](toolkits.md)) is separate: it lets an agent post to Slack. A bot's token is never read from the environment.
