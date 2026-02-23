# PTF Management Tools

Tools extracted from `tools/ptf_tools.yaml`. These are read-only tools for monitoring and managing Program Temporary Fixes (PTFs) and PTF groups on IBM i systems.

## check_ptf_currency

**Description:** Check PTF group currency status for the current system release. Shows which PTF groups are current, outdated, or have updates available.

**Domain:** system | **Category:** ptf-management

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `currency_filter` | string | No | `*ALL` | Filter by currency status (e.g., `UPDATE AVAILABLE`, `CURRENT`, `*ALL`). |

### SQL Statement

```sql
WITH iLevel(iVersion, iRelease) AS (
  SELECT OS_VERSION, OS_RELEASE
  FROM SYSIBMADM.ENV_SYS_INFO
)
SELECT P.PTF_GROUP_CURRENCY,
       P.PTF_GROUP_ID,
       P.PTF_GROUP_TITLE,
       P.PTF_GROUP_LEVEL_INSTALLED,
       P.PTF_GROUP_LEVEL_AVAILABLE,
       P.LAST_UPDATED_BY_IBM,
       P.PTF_GROUP_RELEASE,
       P.PTF_GROUP_STATUS_ON_SYSTEM,
       (P.PTF_GROUP_LEVEL_AVAILABLE - P.PTF_GROUP_LEVEL_INSTALLED) AS LEVELS_BEHIND
FROM iLevel, SYSTOOLS.GROUP_PTF_CURRENCY P
WHERE PTF_GROUP_RELEASE = 'R' CONCAT iVersion CONCAT iRelease CONCAT '0'
  AND (:currency_filter = '*ALL' OR P.PTF_GROUP_CURRENCY LIKE '%' CONCAT :currency_filter CONCAT '%')
ORDER BY PTF_GROUP_LEVEL_AVAILABLE - PTF_GROUP_LEVEL_INSTALLED DESC
FETCH FIRST 100 ROWS ONLY
```

---

## list_outdated_ptf_groups

**Description:** List only PTF groups that have updates available, showing how many levels behind each group is.

**Domain:** system | **Category:** ptf-management

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `min_levels_behind` | integer | No | `1` | Minimum number of levels behind to include in results (1-100). |

### SQL Statement

```sql
WITH iLevel(iVersion, iRelease) AS (
  SELECT OS_VERSION, OS_RELEASE
  FROM SYSIBMADM.ENV_SYS_INFO
)
SELECT P.PTF_GROUP_ID,
       P.PTF_GROUP_TITLE,
       P.PTF_GROUP_LEVEL_INSTALLED,
       P.PTF_GROUP_LEVEL_AVAILABLE,
       (P.PTF_GROUP_LEVEL_AVAILABLE - P.PTF_GROUP_LEVEL_INSTALLED) AS LEVELS_BEHIND,
       P.LAST_UPDATED_BY_IBM,
       P.PTF_GROUP_STATUS_ON_SYSTEM
FROM iLevel, SYSTOOLS.GROUP_PTF_CURRENCY P
WHERE PTF_GROUP_RELEASE = 'R' CONCAT iVersion CONCAT iRelease CONCAT '0'
  AND P.PTF_GROUP_CURRENCY = 'UPDATE AVAILABLE'
  AND (P.PTF_GROUP_LEVEL_AVAILABLE - P.PTF_GROUP_LEVEL_INSTALLED) >= :min_levels_behind
ORDER BY PTF_GROUP_LEVEL_AVAILABLE - PTF_GROUP_LEVEL_INSTALLED DESC
FETCH FIRST 50 ROWS ONLY
```

---

## get_ptf_group_details

**Description:** Get detailed information about a specific PTF group, including all installed levels and their status.

**Domain:** system | **Category:** ptf-management

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `ptf_group_name` | string | No | — | PTF group name or prefix (e.g., `SF99730`, `SF997`), 2-10 characters. |

### SQL Statement

```sql
SELECT PTF_GROUP_NAME,
       PTF_GROUP_DESCRIPTION,
       PTF_GROUP_LEVEL,
       PTF_GROUP_TARGET_RELEASE,
       PTF_GROUP_STATUS,
       COLLECTED_TIME
FROM QSYS2.GROUP_PTF_INFO
WHERE PTF_GROUP_NAME LIKE :ptf_group_name CONCAT '%'
ORDER BY PTF_GROUP_LEVEL DESC
FETCH FIRST 20 ROWS ONLY
```

---

## list_installed_ptf_groups

**Description:** List all PTF groups currently installed on the system with optional filtering by status and release.

**Domain:** system | **Category:** ptf-management

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `status_filter` | string | No | `*ALL` | Filter by status: `INSTALLED`, `APPLY AT NEXT IPL`, or `*ALL`. |
| `release_filter` | string | No | `*ALL` | Filter by release (e.g., `R740`, `R750`) or `*ALL`. |

### SQL Statement

```sql
SELECT PTF_GROUP_NAME,
       PTF_GROUP_DESCRIPTION,
       PTF_GROUP_LEVEL,
       PTF_GROUP_TARGET_RELEASE,
       PTF_GROUP_STATUS
FROM QSYS2.GROUP_PTF_INFO
WHERE (:status_filter = '*ALL' OR PTF_GROUP_STATUS = :status_filter)
  AND (:release_filter = '*ALL' OR PTF_GROUP_TARGET_RELEASE LIKE :release_filter CONCAT '%')
ORDER BY PTF_GROUP_NAME, PTF_GROUP_LEVEL DESC
FETCH FIRST 100 ROWS ONLY
```

---

## summarize_ptf_status

**Description:** Get a high-level summary of PTF currency status including counts of current, outdated, and unavailable groups.

**Domain:** system | **Category:** ptf-management

### Parameters

None.

### SQL Statement

```sql
WITH iLevel(iVersion, iRelease) AS (
  SELECT OS_VERSION, OS_RELEASE
  FROM SYSIBMADM.ENV_SYS_INFO
)
SELECT
  COUNT(*) AS TOTAL_PTF_GROUPS,
  SUM(CASE WHEN P.PTF_GROUP_CURRENCY LIKE '%CURRENT%' THEN 1 ELSE 0 END) AS CURRENT_GROUPS,
  SUM(CASE WHEN P.PTF_GROUP_CURRENCY = 'UPDATE AVAILABLE' THEN 1 ELSE 0 END) AS UPDATES_AVAILABLE,
  SUM(CASE WHEN P.PTF_GROUP_CURRENCY LIKE '%NOT AVAILABLE%' THEN 1 ELSE 0 END) AS INFO_NOT_AVAILABLE,
  AVG(P.PTF_GROUP_LEVEL_AVAILABLE - P.PTF_GROUP_LEVEL_INSTALLED) AS AVG_LEVELS_BEHIND,
  MAX(P.PTF_GROUP_LEVEL_AVAILABLE - P.PTF_GROUP_LEVEL_INSTALLED) AS MAX_LEVELS_BEHIND
FROM iLevel, SYSTOOLS.GROUP_PTF_CURRENCY P
WHERE PTF_GROUP_RELEASE = 'R' CONCAT iVersion CONCAT iRelease CONCAT '0'
```

---

## find_critical_ptf_updates

**Description:** Identify PTF groups that are significantly behind (critical updates needed), sorted by severity.

**Domain:** system | **Category:** ptf-management

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `critical_threshold` | integer | No | `5` | Number of levels behind to consider critical (1-100). |

### SQL Statement

```sql
WITH iLevel(iVersion, iRelease) AS (
  SELECT OS_VERSION, OS_RELEASE
  FROM SYSIBMADM.ENV_SYS_INFO
)
SELECT P.PTF_GROUP_ID,
       P.PTF_GROUP_TITLE,
       P.PTF_GROUP_LEVEL_INSTALLED,
       P.PTF_GROUP_LEVEL_AVAILABLE,
       (P.PTF_GROUP_LEVEL_AVAILABLE - P.PTF_GROUP_LEVEL_INSTALLED) AS LEVELS_BEHIND,
       P.LAST_UPDATED_BY_IBM,
       P.PTF_GROUP_STATUS_ON_SYSTEM,
       P.PTF_GROUP_CURRENCY
FROM iLevel, SYSTOOLS.GROUP_PTF_CURRENCY P
WHERE PTF_GROUP_RELEASE = 'R' CONCAT iVersion CONCAT iRelease CONCAT '0'
  AND (P.PTF_GROUP_LEVEL_AVAILABLE - P.PTF_GROUP_LEVEL_INSTALLED) >= :critical_threshold
ORDER BY (P.PTF_GROUP_LEVEL_AVAILABLE - P.PTF_GROUP_LEVEL_INSTALLED) DESC
FETCH FIRST 25 ROWS ONLY
```
