# Library List Security Tools

Tools for retrieving, analyzing, and identifying security vulnerabilities in the IBM i library list configuration. Protects against 'Uncontrolled Search Path Element' attacks (CWE-427). Based on SQL scripts by Scott Forstie.

**Source:** `tools/library-list-security.yaml`

---

## get_system_library_list_config

**Description:** Retrieve the system portion of the library list configuration from system values

**Parameters:** None

**Annotations:**
- Domain: security
- Category: library-list
- Read-only: Yes
- Idempotent: Yes

**SQL Statement:**

```sql
SELECT system_value
  FROM qsys2.system_value_info
  WHERE system_value_name = 'QSYSLIBL'
```

> **Context:** QSYSLIBL defines the system portion of the library list. Libraries in this portion are searched first during object resolution. Unauthorized modification of this value is a critical security risk.

---

## get_system_library_list_details

**Description:** Get detailed information about the system portion of the library list

**Parameters:** None

**Annotations:**
- Domain: security
- Category: library-list
- Read-only: Yes
- Idempotent: Yes

**SQL Statement:**

```sql
SELECT *
  FROM qsys2.library_list_info
  WHERE "TYPE" = 'SYSTEM'
```

---

## check_chgsyslibl_security

**Description:** Check if the Change System Library List command is properly secured (should be *EXCLUDE for *PUBLIC)

**Parameters:** None

**Annotations:**
- Domain: security
- Category: library-list
- Read-only: Yes
- Idempotent: Yes

**SQL Statement:**

```sql
SELECT object_authority
  FROM qsys2.object_privileges
  WHERE system_object_schema = 'QSYS'
    AND system_object_name = 'CHGSYSLIBL'
    AND object_type = '*CMD'
    AND authorization_name = '*PUBLIC'
```

> **Security requirement:** The CHGSYSLIBL command should have *PUBLIC authority set to *EXCLUDE. If *PUBLIC has *USE or higher, any user can modify the system library list, which is a critical vulnerability.

---

## get_user_library_list_config

**Description:** Retrieve the user portion of the library list configuration from system values

**Parameters:** None

**Annotations:**
- Domain: security
- Category: library-list
- Read-only: Yes
- Idempotent: Yes

**SQL Statement:**

```sql
SELECT system_value
  FROM qsys2.system_value_info
  WHERE system_value_name = 'QUSRLIBL'
```

> **Context:** QUSRLIBL defines the default user portion of the library list. Individual jobs may have different user library lists based on job description or runtime changes.

---

## get_complete_library_list

**Description:** Get detailed information about the complete library list

**Parameters:** None

**Annotations:**
- Domain: security
- Category: library-list
- Read-only: Yes
- Idempotent: Yes

**SQL Statement:**

```sql
SELECT *
  FROM qsys2.library_list_info
```

> **Result columns:**
> - **ORDINAL_POSITION** - Position in library list (search order)
> - **SYSTEM_SCHEMA_NAME** - Library name
> - **TYPE** - SYSTEM, PRODUCT, CURRENT, or USER
> - **SCHEMA_NAME** - SQL schema name equivalent

---

## analyze_library_list_security

**Description:** Analyze the security configuration of all libraries in the library list

**Parameters:** None

**Annotations:**
- Domain: security
- Category: library-list-security
- Read-only: Yes
- Idempotent: Yes

**SQL Statement:**

```sql
SELECT libl.*, priv.*
  FROM qsys2.library_list_info libl, LATERAL (
         SELECT *
           FROM TABLE (
               qsys2.object_privileges(
                 system_object_schema => 'QSYS',
                 system_object_name   => system_schema_name,
                 object_type          => '*LIB')
             )
       ) priv
  WHERE priv.authorization_user = '*PUBLIC'
```

> **Note:** Uses LATERAL join to correlate each library list entry with its *PUBLIC authority settings. Returns one row per library showing the complete authority configuration.

---

## find_vulnerable_libraries

**Description:** Identify libraries in the library list with *PUBLIC authority not set to *USE (potential security risk)

**Parameters:** None

**Annotations:**
- Domain: security
- Category: library-list-security
- Read-only: Yes
- Idempotent: Yes

**SQL Statement:**

```sql
SELECT libl.system_schema_name AS lib_name, priv.authorization_user AS user_name,
       priv.object_authority
  FROM qsys2.library_list_info libl, LATERAL (
         SELECT *
           FROM TABLE (
               qsys2.object_privileges(
                 system_object_schema => 'QSYS',
                 system_object_name => system_schema_name,
                 object_type => '*LIB')
             )
       ) priv
  WHERE priv.authorization_user = '*PUBLIC'
    AND priv.object_authority   <> '*USE'
    AND libl.system_schema_name NOT IN ('QTEMP')
```

> **Note:** Excludes QTEMP since it is a per-job temporary library. Libraries where *PUBLIC has more than *USE authority are flagged because users could potentially create objects in those libraries, enabling search path attacks.

---

## check_library_security

**Description:** Check the security configuration of a specific library

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `library_name` | string | Yes | - | Name of the library to check |

**Annotations:**
- Domain: security
- Category: library-list-security
- Read-only: Yes
- Idempotent: Yes

**SQL Statement:**

```sql
SELECT priv.*
  FROM TABLE (
      qsys2.object_privileges(
        system_object_schema => 'QSYS',
        system_object_name => :library_name,
        object_type => '*LIB')
    ) priv
  WHERE priv.authorization_user = '*PUBLIC'
```

> **Usage:** Pass the library name (e.g., 'MYLIB') to check what *PUBLIC authority is configured. Useful for investigating specific libraries identified by `find_vulnerable_libraries`.
