# Journal Inspector Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-journal-inspector`
- **Name:** IBM i Journal Inspector
- **Domain:** Journaling / Audit
- **Learning Namespace:** `nav`
- **Toolsets:** `journal_management` + `service_discovery`
- **Service Category:** `JOURNAL` (from `QSYS2.SERVICES_INFO`)

## Architecture: Curated + Discovery

The journal agent follows the iAssist factory pattern:

1. **3 curated YAML tools** — highest-value, pre-optimized read-only operations
2. **Service discovery tool** — queries `QSYS2.SERVICES_INFO` for the JOURNAL category
3. **Dynamic SQL capability** — `execute_sql` / `validate_query` / `describe_sql_object` pipeline
4. **Instructions with precedence**: curated tools → discovery → custom SQL

## Service Catalog

50 services exist in the JOURNAL category. We curate 3 as read-only tools.

### Curated Tools (3)

| # | Tool Name | Source Service | SQL Type | Purpose |
|---|-----------|---------------|----------|---------|
| 1 | `list_journals` | `QSYS2.JOURNAL_INFO` | VIEW | List journals on the system |
| 2 | `list_journal_receivers` | `QSYS2.JOURNAL_RECEIVER_INFO` | VIEW | Check receiver status and sizing |
| 3 | `list_journaled_objects` | `QSYS2.JOURNALED_OBJECTS` | VIEW | See which objects are journaled |

### Not Curated (available via discovery + dynamic SQL)

This is one of the largest service categories on IBM i, with 47 additional services available via discovery. Key examples include:

- **QSYS2.DISPLAY_JOURNAL** — Retrieve journal entries (complex query, requires journal context)
- **QSYS2.JOURNAL_ENTRY_INFO** — Detailed journal entry metadata
- **QSYS2.AUDIT_JOURNAL_AF** — Authority failure audit entries
- **QSYS2.AUDIT_JOURNAL_AP** — Adoption of authority audit entries
- **QSYS2.AUDIT_JOURNAL_CA** — Command string audit entries
- **QSYS2.AUDIT_JOURNAL_CD** — Change directory entry audit entries
- **QSYS2.AUDIT_JOURNAL_CO** — Create object audit entries
- **QSYS2.AUDIT_JOURNAL_CP** — User profile changed audit entries
- **QSYS2.AUDIT_JOURNAL_CQ** — Change of object audit entries
- **QSYS2.AUDIT_JOURNAL_CU** — Cluster operations audit entries
- **QSYS2.AUDIT_JOURNAL_CV** — Connection verified audit entries
- **QSYS2.AUDIT_JOURNAL_CY** — Cryptographic audit entries
- **QSYS2.AUDIT_JOURNAL_DO** — Delete object audit entries
- **QSYS2.AUDIT_JOURNAL_DS** — DST security change audit entries
- **QSYS2.AUDIT_JOURNAL_EV** — Environment variable audit entries
- **QSYS2.AUDIT_JOURNAL_GR** — Generic record audit entries
- **QSYS2.AUDIT_JOURNAL_GS** — Socket descriptor given/received audit entries
- **QSYS2.AUDIT_JOURNAL_IP** — Interprocess communication audit entries
- **QSYS2.AUDIT_JOURNAL_IR** — IP rules audit entries
- **QSYS2.AUDIT_JOURNAL_IS** — Internet security audit entries
- **QSYS2.AUDIT_JOURNAL_JD** — Journal detail audit entries
- **QSYS2.AUDIT_JOURNAL_JS** — Job actions audit entries
- **QSYS2.AUDIT_JOURNAL_KF** — Kerberos failures audit entries
- **QSYS2.AUDIT_JOURNAL_ML** — Action on mail audit entries
- **QSYS2.AUDIT_JOURNAL_NA** — Network attribute changes audit entries
- **QSYS2.AUDIT_JOURNAL_NE** — Network endpoint audit entries
- **QSYS2.AUDIT_JOURNAL_OM** — Object management audit entries
- **QSYS2.AUDIT_JOURNAL_OR** — Object restored audit entries
- **QSYS2.AUDIT_JOURNAL_OW** — Ownership change audit entries
- **QSYS2.AUDIT_JOURNAL_PA** — Program adopt/swap audit entries
- **QSYS2.AUDIT_JOURNAL_PG** — Change of primary group audit entries
- **QSYS2.AUDIT_JOURNAL_PO** — Print output audit entries
- **QSYS2.AUDIT_JOURNAL_PS** — Profile swapped audit entries
- **QSYS2.AUDIT_JOURNAL_PW** — Password invalid audit entries
- **QSYS2.AUDIT_JOURNAL_RA** — Authority change during restore audit entries
- **QSYS2.AUDIT_JOURNAL_RJ** — Restore job action audit entries
- **QSYS2.AUDIT_JOURNAL_RO** — Restore of owner changed audit entries
- **QSYS2.AUDIT_JOURNAL_RP** — Restore of primary group changed audit entries
- **QSYS2.AUDIT_JOURNAL_RQ** — Restore of object audit entries
- **QSYS2.AUDIT_JOURNAL_RU** — Restore of authorization list audit entries
- **QSYS2.AUDIT_JOURNAL_RZ** — Restore of changed object audit entries
- **QSYS2.AUDIT_JOURNAL_SE** — Subsystem routing entry audit entries
- **QSYS2.AUDIT_JOURNAL_SF** — Spool file action audit entries
- **QSYS2.AUDIT_JOURNAL_SM** — System management audit entries
- **QSYS2.AUDIT_JOURNAL_SO** — Server security audit entries
- **QSYS2.AUDIT_JOURNAL_ST** — Service tool audit entries
- **QSYS2.AUDIT_JOURNAL_SV** — System value changed audit entries

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services('JOURNAL')` for additional services
3. **Dynamic SQL** — `validate_query` → `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Workflow

```
1. Discover journals
   list_journals

2. Check receivers
   list_journal_receivers

3. Track journaled objects
   list_journaled_objects

4. Advanced operations
   list_sql_services('JOURNAL') → validate_query → execute_sql
```

## Files

| File | Purpose |
|------|---------|
| `tools/journal-management.yaml` | 3 curated tool definitions |
| `tools/service-discovery.yaml` | Shared discovery tool |
| `agents/journal_agent.py` | Agent + team member |
| `docs/iassist/journal.md` | This documentation |

## Usage Examples

```bash
# CLI one-shot
uv run python cli.py --agent journal --prompt "What journals exist on this system? Show me their receivers."

# Interactive REPL
uv run python cli.py --agent journal

# Discovery test
uv run python cli.py --agent journal --prompt "What other journal services are available beyond your built-in tools?"
```

## Factory Repeatability

This agent was built using the iAssist factory pattern. To create the next category agent:

1. Query `SERVICES_INFO WHERE SERVICE_CATEGORY = '{NEXT}'`
2. Curate 5-10 highest-value services → `tools/<slug>.yaml`
3. `uv run python parse_mcp_tools.py`
4. Create `agents/<slug>_agent.py` with curated + `service_discovery` + SQL_TOOLS
5. Register in `app/main.py` + `cli.py`
6. Add tests + docs using the template
