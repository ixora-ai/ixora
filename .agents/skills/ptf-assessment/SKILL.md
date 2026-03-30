---
name: ptf-assessment
description: >
  PTF currency assessment and maintenance planning procedure. Load when the
  user asks about PTF status, outdated groups, critical updates, patch
  currency, or system maintenance planning.
---

# PTF Assessment Procedure

Systematic assessment of IBM i PTF currency using ptf_management tools.
Produces a severity-rated summary with prioritized maintenance recommendations.

## Quick Dispatch

| Question | Tool | Toolset |
|----------|------|---------|
| Overall PTF status summary | `summarize_ptf_status` | ptf_management |
| Currency against IBM benchmarks | `check_ptf_currency` | ptf_management |
| Which groups need attention? | `list_outdated_ptf_groups` | ptf_management |
| HIPER/Security critical updates | `find_critical_ptf_updates` | ptf_management |
| Details on a specific PTF group | `get_ptf_group_details` | ptf_management |
| All installed PTF groups | `list_installed_ptf_groups` | ptf_management |
| Verify a specific product's integrity | `execute_cl_command` | system_actions |

## Procedure

### Step 1: Get PTF status overview

Call `summarize_ptf_status` first. This is always the starting point. It
returns high-level counts of current, outdated, and unavailable PTF groups —
an overall currency snapshot.

Record the counts for severity assessment in Step 4.

### Step 2: Check currency against IBM benchmarks

Call `check_ptf_currency` to compare each installed PTF group against IBM's
published group levels. This shows how current each group is and how many
levels behind.

Review the currency status for each group. Groups marked "UPDATE AVAILABLE"
need attention; groups not available in the catalog may indicate an older
release.

### Step 3: Identify outdated groups

Call `list_outdated_ptf_groups` to focus on groups that need attention. This
filters to only the groups that are behind IBM's current levels.

For each outdated group, note:
- The PTF group ID and title
- How many levels behind it is
- Whether it is a HIPER, Security, or routine group

### Step 4: Prioritize critical updates

Call `find_critical_ptf_updates` to identify the highest-priority groups.
HIPER (High Impact Pervasive) and Security groups are always the top priority.

Rate overall severity using these thresholds:

| Condition | Severity |
|-----------|----------|
| HIPER or Security groups behind | CRITICAL |
| Any group > 3 levels behind | CRITICAL |
| Groups 1-3 levels behind | WARNING |
| Technology Refresh available but not applied | WARNING |
| All groups current within 1 level | NORMAL |

### Step 5: Get details on priority groups

For each group rated CRITICAL or WARNING, call `get_ptf_group_details` to
retrieve the specific PTF group information — installed level, available
level, status, and related PTFs.

Present this information to help the admin plan the update sequence.

## Presenting Findings

Structure the response as:

1. **Overall PTF Status** — one-line summary with highest severity
2. **Currency Summary** — table of PTF groups with status, levels installed
   vs available, and levels behind
3. **Critical Updates** — HIPER and Security groups that need immediate
   attention, with severity rating
4. **Maintenance Recommendations** — prioritized update sequence:
   - HIPER and Security groups first
   - Groups most levels behind second
   - Technology Refreshes third
   - Note which groups require an IPL to activate

## Product Integrity Check (via CL command)

When the admin wants to verify a specific product's integrity (e.g., after
a failed PTF install or suspected corruption), use `execute_cl_command`
with `CHKPRDOPT` instead of the slow `check_product_options` SQL function.

**Target a specific product:**
```
CHKPRDOPT PRDID(5770SS1) RLS(V7R4M0) OPTION(*BASE) LODID(*ALL) CHKSIG(*SIGNED) DETAIL(*FULL)
```

**Common product IDs:**
- `5770SS1` — IBM i OS
- `5770ST1` — DB2 for i
- `5770DG1` — HTTP Server
- `5770JV1` — Java
- `5770WDS` — ILE compilers (RPG, COBOL, C/C++)

**Parameters:**
- `PRDID` — product ID (use `get_software_products` to find installed IDs)
- `RLS` — release level (e.g., `V7R4M0`, or `*OPSYS` for current release)
- `OPTION(*BASE)` — base option, or specific option number
- `LODID(*ALL)` — check all loads
- `CHKSIG(*SIGNED)` — verify digital signatures
- `DETAIL(*FULL)` — full detail output

**When to use this vs check_product_options:**
- Specific product suspicion → `CHKPRDOPT` via CL (seconds, targeted)
- Full system audit of all products → `check_product_options` SQL (minutes,
  comprehensive — note: may timeout with default MCP settings)

## Critical Gotchas

- PTF group levels are release-specific — ensure the group release matches
  the system release. `check_ptf_currency` handles this automatically by
  filtering to the current release.
- HIPER (High Impact Pervasive) and Security groups are ALWAYS highest
  priority regardless of how many levels behind they are.
- "Levels behind" means cumulative group levels, not individual PTFs. Each
  level may contain many individual PTFs.
- `check_ptf_currency` compares against IBM's published group levels. This
  requires the system to have recent data from IBM — note if the comparison
  data seems stale.
- Some PTF groups require an IPL to fully activate. Always note IPL
  requirements in maintenance planning recommendations.
- Groups showing "NOT AVAILABLE" in the currency check may indicate the
  system is on an older release where that group is no longer published.
