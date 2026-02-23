# System Administration Tools (SQL Services Explorer)

Tools extracted from `tools/sys-admin.yaml`. These are read-only tools for discovering and exploring IBM i SQL services available through QSYS2, SYSTOOLS, and other system schemas via `QSYS2.SERVICES_INFO`.

## list_service_categories

**Description:** List all service categories with counts of services in each.

**Domain:** sysadmin | **Category:** discovery

### Parameters

None.

### SQL Statement

```sql
SELECT service_category,
       COUNT(*) AS service_count
  FROM qsys2.services_info
  GROUP BY service_category
  ORDER BY service_count DESC, service_category
```

---

## list_services_by_category

**Description:** Browse services for a specific category with key details.

**Domain:** sysadmin | **Category:** browse

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `category` | string | Yes | — | Exact value of SERVICE_CATEGORY to filter by. |

### SQL Statement

```sql
SELECT service_schema_name,
       service_name,
       sql_object_type,
       object_type,
       system_object_name,
       earliest_possible_release,
       latest_db2_group_level,
       initial_db2_group_level
  FROM qsys2.services_info
  WHERE service_category = :category
  ORDER BY service_schema_name, service_name
```

---

## search_services_by_name

**Description:** Case-insensitive search of services by name (contains match).

**Domain:** sysadmin | **Category:** search

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `name_contains` | string | Yes (min 2 chars) | — | Substring to search for in SERVICE_NAME. |

### SQL Statement

```sql
SELECT service_category,
       service_schema_name,
       service_name,
       sql_object_type,
       earliest_possible_release
  FROM qsys2.services_info
  WHERE UPPER(service_name) LIKE UPPER('%' CONCAT :name_contains CONCAT '%')
  ORDER BY service_category, service_schema_name, service_name
```

---

## list_services_by_schema

**Description:** List services provided by a specific schema (e.g., QSYS2, SYSTOOLS).

**Domain:** sysadmin | **Category:** browse

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `schema_name` | string | Yes (min 1 char) | — | Schema name (library), e.g., `QSYS2` or `SYSTOOLS`. |

### SQL Statement

```sql
SELECT service_category,
       service_name,
       sql_object_type,
       earliest_possible_release
  FROM qsys2.services_info
  WHERE service_schema_name = UPPER(:schema_name)
  ORDER BY service_category, service_name
```

---

## list_services_by_sql_object_type

**Description:** List services by SQL object type (VIEW, PROCEDURE, SCALAR FUNCTION, etc.).

**Domain:** sysadmin | **Category:** browse

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `sql_object_type` | string | Yes | — | SQL object type to filter by. Enum: `VIEW`, `PROCEDURE`, `SCALAR FUNCTION`, `TABLE FUNCTION`, `TABLE`. |

### SQL Statement

```sql
SELECT service_category,
       service_schema_name,
       service_name,
       sql_object_type,
       earliest_possible_release
  FROM qsys2.services_info
  WHERE sql_object_type = :sql_object_type
  ORDER BY service_category, service_schema_name, service_name
```

---

## get_service_example

**Description:** Retrieve the example SQL/usage snippet for a specific service.

**Domain:** sysadmin | **Category:** reference

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `schema_name` | string | Yes | — | Schema name containing the service (e.g., `QSYS2`). |
| `service_name` | string | Yes | — | Exact SERVICE_NAME (case-insensitive match used). |

### SQL Statement

```sql
SELECT service_schema_name,
       service_name,
       example
  FROM qsys2.services_info
  WHERE service_schema_name = UPPER(:schema_name)
    AND service_name = UPPER(:service_name)
```

---

## where_is_service

**Description:** Locate a service by name and return its schema and object metadata.

**Domain:** sysadmin | **Category:** search

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `service_name` | string | Yes | — | Exact SERVICE_NAME to locate. |

### SQL Statement

```sql
SELECT service_category,
       service_schema_name,
       service_name,
       sql_object_type,
       object_type,
       system_object_name,
       earliest_possible_release
  FROM qsys2.services_info
  WHERE UPPER(service_name) = UPPER(:service_name)
  ORDER BY service_schema_name
```

---

## search_examples_for_keyword

**Description:** Search the EXAMPLE text for a keyword or phrase (case-insensitive).

**Domain:** sysadmin | **Category:** search

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `keyword` | string | Yes (min 2 chars) | — | Keyword or phrase to search for within EXAMPLE text. |

### SQL Statement

```sql
SELECT service_category,
       service_schema_name,
       service_name,
       SUBSTR(example, 1, 300) AS example_snippet
  FROM qsys2.services_info
  WHERE example IS NOT NULL
    AND UPPER(example) LIKE UPPER('%' CONCAT :keyword CONCAT '%')
  ORDER BY service_category, service_schema_name, service_name
```

---

## count_services_by_schema

**Description:** Count services by providing schema.

**Domain:** sysadmin | **Category:** discovery

### Parameters

None.

### SQL Statement

```sql
SELECT service_schema_name,
       COUNT(*) AS service_count
  FROM qsys2.services_info
  GROUP BY service_schema_name
  ORDER BY service_count DESC, service_schema_name
```

---

## count_services_by_sql_object_type

**Description:** Summarize services by SQL object type.

**Domain:** sysadmin | **Category:** discovery

### Parameters

None.

### SQL Statement

```sql
SELECT sql_object_type,
       COUNT(*) AS service_count
  FROM qsys2.services_info
  GROUP BY sql_object_type
  ORDER BY service_count DESC, sql_object_type
```

---

## list_categories_for_schema

**Description:** Show which categories exist within a given schema.

**Domain:** sysadmin | **Category:** discovery

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `schema_name` | string | Yes | — | Schema name to summarize (e.g., `QSYS2`). |

### SQL Statement

```sql
SELECT service_schema_name,
       service_category,
       COUNT(*) AS service_count
  FROM qsys2.services_info
  WHERE service_schema_name = UPPER(:schema_name)
  GROUP BY service_schema_name, service_category
  ORDER BY service_count DESC, service_category
```
