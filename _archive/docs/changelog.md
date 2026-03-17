# Changelog — `feat/more-agents-and-workflows`

**Summary:** 12 commits, 42 files changed, ~3,410 insertions, ~267 deletions.

## Commits

| Hash | Type | Description |
|------|------|-------------|
| `0756b3d` | feat | Add YAML-based model configuration with per-agent overrides |
| `2724ca8` | feat | Add MCP tool definitions for new agent domains |
| `a68c778` | feat | Split security_audit_agent into assessment and remediation agents |
| `bdb6ca3` | feat | Add navigation domain agents (IFS, object, journal, message queue) |
| `6fecc85` | feat | Add operations domain agents (job, sysadmin, system health) |
| `a0191db` | feat | Add specialized sub-teams for domain grouping |
| `870d75f` | feat | Add multi-step investigation workflows |
| `1376245` | feat | Restructure ibmi_team as master triage team with WorkflowTools |
| `f9402bd` | feat | Register new agents, workflows, and UI prompts in app entry points |
| `350e626` | feat | Add hybrid two-tier learning system for IBM i agents |
| `91c9f92` | refactor | Replace manual team members with Agent.deep_copy() |
| `51dbcb8` | style | Fix import sorting |

## What's New

### 9 New Agents

| Agent | File | Domain |
|-------|------|--------|
| IFS Navigator | `agents/ifs_agent.py` | Navigation |
| Object Navigator | `agents/object_agent.py` | Navigation |
| Journal Inspector | `agents/journal_agent.py` | Navigation |
| Message Queue Monitor | `agents/message_queue_agent.py` | Navigation |
| Job Management | `agents/job_agent.py` | Operations |
| SQL Services Explorer | `agents/sysadmin_agent.py` | Operations |
| System Health | `agents/system_health_agent.py` | Operations |
| Security Assessment | `agents/security_assessment_agent.py` | Security |
| Security Remediation | `agents/security_remediation_agent.py` | Security |

The old `security_audit_agent.py` was split into assessment and remediation specialists.

### 4 Sub-Teams

| Team | File | Members |
|------|------|---------|
| Security Team | `teams/security_team.py` | Assessment, Remediation, Library List |
| Operations Team | `teams/operations_team.py` | Performance, PTF, Job, System Health |
| Database Team | `teams/database_team.py` | Text2SQL, Sysadmin |
| Navigation Team | `teams/navigation_team.py` | Object, IFS, Message Queue, Journal |

### 3 Workflows

| Workflow | File | Pattern |
|----------|------|---------|
| Performance Investigation | `workflows/performance_investigation.py` | Step → Step → Router → Step |
| Security Compliance | `workflows/security_compliance.py` | Parallel → Step → Condition |
| System Health Check | `workflows/system_health_check.py` | Parallel → Step |

### Learning System

- `agents/learn/` — New package with shared knowledge base, learning machine factories, and system profile store
- All agents now have domain-namespaced learning
- Team leader gets full learning suite with EntityMemory, DecisionLog, and SystemProfileStore

### Infrastructure Changes

- `agent_models.yaml` — Centralized model configuration
- `agents/base.py` — Added `get_model()`, `mcp_tools()`, `exa_tools()` helpers
- `Agent.deep_copy()` — Replaced manual team member definitions
- 6 new MCP tool YAML files for new agent domains
- `app/main.py` — Registers all new agents, teams, workflows
- `cli.py` — Expanded agent list with all new agents, teams, and workflows
- `app/config/app.yaml` — UI quick-prompt suggestions

## Files Changed

| Category | Files | Lines |
|----------|-------|-------|
| New agents | 9 files | ~1,395 |
| New teams | 5 files (4 sub-teams + `__init__`) | ~270 |
| New workflows | 4 files (3 workflows + `__init__`) | ~664 |
| Learning system | 4 files | ~360 |
| Tool definitions | 6 YAML + toolsets.json | ~583 |
| Modified agents | 6 files (deep_copy refactor) | ~84 |
| Infrastructure | base.py, main.py, cli.py, config.yaml, agent_models.yaml | ~162 |
