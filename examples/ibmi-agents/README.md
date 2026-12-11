# IBM i agents

These four agents and the team that leads them were Ixora's built-in IBM i agents and IBM i team. They are now example `ixora/v3` manifests. Each agent folder holds the agent's `agent.yaml` and the `instructions.md` it names, and the `ibmi-team` folder holds the team's `team.yaml` and its leader's `instructions.md`. No folder refers to a file outside itself, so you can copy one out of this repository as a unit.

| Agent | What it does | IBM i source |
|---|---|---|
| [ibmi-agent](ibmi-agent) | Answers questions about one IBM i and runs SQL and CL on it, with approval for anything that changes the system | `system` |
| [ibmi-security-agent](ibmi-security-agent) | Investigates security posture: library lists, adopted authority, `*PUBLIC` exposure and security system values. It is the only one whose curated toolsets hold tools marked `confirm: true`, which pause for approval | `system` |
| [ibmi-sysadmin-agent](ibmi-sysadmin-agent) | Investigates jobs, job logs, performance, PTFs, CVEs and configuration | `system` |
| [ibmi-knowledge-agent](ibmi-knowledge-agent) | Answers IBM i questions from uploaded documents and the web | none |
| [ibmi-team](ibmi-team) | A team whose leader routes each request to the four agents above and combines their answers | none of its own |

## Apply one

Each agent with an IBM i source declares it as `system: {type: ibmi, connection: system}`. The name `system` is a placeholder, so you name your own stored IBM i connection with `--connection` when you apply. Run these commands from the root of this repository, with `acmedev` replaced by the name of your connection:

```bash
ixora agents apply examples/ibmi-agents/ibmi-agent --connection system=acmedev
ixora agents run ibmi-agent 'Which subsystems are active?'
```

`ibmi-knowledge-agent` has no IBM i source, so it is applied without `--connection`.

## Apply the team

The team names the four agents as its members, so you apply the agents first and the team last. Run these commands from the root of this repository, with `acmedev` replaced by the name of your IBM i connection:

```bash
ixora agents apply examples/ibmi-agents/ibmi-agent --connection system=acmedev
ixora agents apply examples/ibmi-agents/ibmi-security-agent --connection system=acmedev
ixora agents apply examples/ibmi-agents/ibmi-sysadmin-agent --connection system=acmedev
ixora agents apply examples/ibmi-agents/ibmi-knowledge-agent
ixora teams apply examples/ibmi-agents/ibmi-team
ixora teams run ibmi-team 'Give me an overview of this system: health, security and pending PTFs.'
```

Each apply of the team pins every member at its current version, so after you apply an agent again, apply the team again for it to run the new version. Whoever applies the team needs the run scope of each member (`agents:<id>:run`), and so does everyone who runs it.

The ids in these manifests are ordinary ids, and the instance reserves none of them. Whoever applies an agent or team with an id first owns it, and afterwards only that owner or an admin may apply to it. When an admin applies over an agent that a member owns, the apply writes a new version but the member stays the owner and can apply their own definition again at any time, and the team runs whichever version was current when the team was last applied. So before you apply these examples for everyone, run `ixora agents list` and `ixora teams list` and check that none of the five ids is there yet. If one is there and you did not apply it yourself, apply the examples under other ids and change the team's `members` to match.

The team differs from the built-in IBM i team it replaces in three ways:

- **The leader has no tools.** The built-in leader carried IBM i tools for small lookups. This leader only delegates, so every IBM i call runs in a member, on that member's own source and under its own approval mode.
- **Each member runs on its own connection.** The built-in team ran every IBM i call on the connection of the applied `ibmi-agent`. Each member of this team runs on the connection its own `system` source names, so the three agents can use three different connections.
- **The members are the applied agents.** The built-in team ran code-defined copies of the four agents. This team runs the stored agents themselves, at the versions its last apply pinned.

## What each agent needs from the instance

A manifest names toolsets, skills, toolkits and knowledge bases, and the instance has to supply each one. Apply checks every name and stops with an error that lists the available ones when a name is missing, so nothing is half applied.

| Agent | Prebuilt toolsets | Skills | Toolkit | Knowledge base |
|---|---|---|---|---|
| `ibmi-agent` | `sql`, `discovery`, `cl` and eight curated toolsets | `ibmi` | `web` | none |
| `ibmi-security-agent` | `sql`, `discovery`, `cl`, `library_list_all`, `security_all` | `attack-vectors`, `audit-journal-analysis`, `authority-exposure`, `system-audit` | `web` | `security-knowledge` |
| `ibmi-sysadmin-agent` | `sql`, `discovery`, `cl` and ten curated toolsets | `sysadmin` | `web` | none |
| `ibmi-knowledge-agent` | none | none | `web` | `user-knowledge` |

- **Toolsets.** The prebuilt toolsets ship in the Ixora image (`tools/*.yaml`), so every instance has them. A toolset that the image no longer ships fails apply with `prebuilt: unknown toolsets`.
- **Skills.** The agents name built-in skills, which the instance loads at start from its `.skills/` folder. Apply resolves a bare skill name to your personal skill first, then the instance skill, then the built-in one, so a personal skill with the same name takes the built-in one's place. If no skill of that name exists, apply fails with `skills: unknown skill`.
- **Knowledge bases.** `security-knowledge` and `user-knowledge` are registered by the instance's `ibmi-core` pack, which the default deployment includes. On an instance without that pack, apply fails with `knowledge: unknown knowledge base` until someone creates a knowledge base with that name (`ixora knowledge create`). The security agent's curated content is in `security-knowledge` only after the instance's knowledge loader has run.
- **The `web` toolkit.** It is built in and searches the web through Parallel, with the instance's `PARALLEL_API_KEY` when one is set and the keyless endpoint otherwise.
- **An IBM i connection.** The three agents with a `system` source need a stored IBM i connection (`ixora connections add`). The agent runs every call as that connection's user profile, so choose a low-authority, read-only profile.
