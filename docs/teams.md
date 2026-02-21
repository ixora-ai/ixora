# Team Coordination

## Architecture

The IBM i Team is a two-tier triage system. A Sonnet-powered leader classifies incoming requests and delegates to specialized sub-teams, each of which has its own Sonnet coordinator managing Haiku specialists.

```
                    +---------------------+
                    |    IBM i Team       |
                    |  (Triage Leader)    |
                    |  Sonnet · coordinate|
                    +---------------------+
                     /    |     |    \    \
                    /     |     |     \    \
    +-----------+ +------+ +------+ +------+ +---------+
    | Security  | | Ops  | | DB   | | Nav  | | Sample  |
    | Team      | | Team | | Team | | Team | | (direct)|
    +-----------+ +------+ +------+ +------+ +---------+
    |           | |      | |      | |      |
    | Assessment| | Perf | |Text2 | |Object|
    | Remediate | | PTF  | |SQL   | |IFS   |
    | LibList   | | Job  | |Sysadm| |MsgQ  |
    |           | |Health| |      | |Journl|
    +-----------+ +------+ +------+ +------+
```

## Triage Leader (`teams/ibmi_team.py`)

| Setting | Value |
|---------|-------|
| ID | `ibmi-team` |
| Mode | `TeamMode.coordinate` |
| Model | Claude Sonnet |
| Members | 4 sub-teams + sample agent (direct) |
| Tools | 3 `WorkflowTools` (performance, security, health) |
| Storage | PostgreSQL |
| Learning | Full team learning suite (see [learning.md](learning.md)) |

The leader's instructions define routing rules:

- **Security Team** — audits, vulnerabilities, user privileges, library list security
- **Operations Team** — performance, CPU/memory, jobs, PTFs, system health
- **Database Team** — SQL queries, schema exploration, SQL service discovery
- **Navigation Team** — objects, IFS, message queues, journals
- **Sample Data** — direct member for SAMPLE database queries
- **Workflows** — for comprehensive investigations (see [workflows.md](workflows.md))

For cross-domain requests, the leader delegates to multiple sub-teams and synthesizes findings.

## Sub-Teams

All sub-teams use `TeamMode.coordinate` with a Sonnet leader managing Haiku specialists.

### Security Team

| File | `teams/security_team.py` |
|------|--------------------------|
| Members | Security Assessment, Security Remediation, Library List Security |
| Routing | Assessment for scanning, Remediation for lockdown, Library List for search path attacks |

### Operations Team

| File | `teams/operations_team.py` |
|------|----------------------------|
| Members | Performance Monitor, PTF Management, Job Management, System Health |
| Routing | Health+Performance for "how is my system", Job for stuck jobs, PTF for patches, Performance for metrics |

### Database Team

| File | `teams/database_team.py` |
|------|--------------------------|
| Members | Text-to-SQL, SQL Services Explorer (Sysadmin) |
| Routing | Text2SQL for queries/data, Sysadmin for service discovery/metadata |

### Navigation Team

| File | `teams/navigation_team.py` |
|------|----------------------------|
| Members | Object Navigator, IFS Navigator, Message Queue Monitor, Journal Inspector |
| Routing | Object for libraries/locks, IFS for files, MsgQ for QSYSOPR/history, Journal for receivers |

## The `deep_copy` Pattern

Team members are created from their main agent using `Agent.deep_copy()`:

```python
performance_team_member = performance_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),  # Haiku
        "role": DESCRIPTION,                                   # Used by team leader
        "id": None,                                            # No registration
    }
)
```

This ensures team members inherit all tools, instructions, and configuration from the main agent while swapping in the cheaper model and removing storage. Changes to the main agent automatically propagate to the team member.
