# IBM i conventions

Foundation knowledge. Apply across SQL, CL, and PASE work.

## Names — the 10-char/long-name dual surface

IBM i stores object names as 10-character system names. SQL added support
for longer names later, but the system name is what the OS sees.

- `QSYS2.SYSTABLES` exposes both: `TABLE_NAME` (the long SQL name, up to
  128 chars) and `SYSTEM_TABLE_NAME` (the 10-char system name).
- When you create a table with a long name, the system auto-generates a
  short name: `CUSTOMER_TRANSACTIONS` → `CUSTOM00001`. The pattern is
  first 6 chars + 5-digit numeric suffix. Two long names sharing the same
  6-char prefix collide via different suffixes.
- CL commands and the IFS see only the short name. SQL accepts either.
- If a user reports "I can't find table X," check both forms:
  ```sql
  SELECT TABLE_SCHEMA, TABLE_NAME, SYSTEM_TABLE_NAME
  FROM QSYS2.SYSTABLES
  WHERE TABLE_NAME LIKE '%CUSTOMER%'
     OR SYSTEM_TABLE_NAME LIKE 'CUSTOM%';
  ```

## Library list — `*LIBL` is per-job and unpredictable

The library list (`*LIBL`) is a per-job ordered list of libraries that
resolves unqualified names. Composition:

- **System portion** (top): set by `QSYSLIBL` system value, fixed for all jobs.
- **Product portion**: set by `QUSRLIBL` system value, often defaults like `QGPL`.
- **Current library** (`*CURLIB`): the user's working library, settable
  per-job with `CHGCURLIB`.
- **User portion**: additions made via `ADDLIBLE` during the job.

**Always qualify SQL names**: `MYLIB.CUSTMAST`, not `CUSTMAST`. Relying on
`*LIBL` makes queries non-portable across jobs and users.

For CL, always library-qualify parameters:
```
DSPFD FILE(MYLIB/CUSTMAST)
```
not
```
DSPFD FILE(CUSTMAST)
```

## `*PUBLIC` authority — verify, don't assume

Every object on the system has an authority list. The pseudo-user `*PUBLIC`
represents "everyone not otherwise listed." Defaults are often more open
than people realize.

- New objects inherit authority from the library's `CRTAUT` attribute.
  `CRTAUT(*USE)` means new objects default to `*PUBLIC *USE` — every user
  can read.
- Check actual authority with `QSYS2.OBJECT_PRIVILEGES`:
  ```sql
  SELECT AUTHORIZATION_NAME, OBJECT_AUTHORITY
  FROM QSYS2.OBJECT_PRIVILEGES
  WHERE OBJECT_SCHEMA = 'MYLIB' AND OBJECT_NAME = 'CUSTMAST';
  ```
- Common authority levels: `*EXCLUDE` (none), `*USE` (read), `*CHANGE`
  (read+write data), `*ALL` (everything including delete).

The dangerous combinations to flag:
- `*PUBLIC *USE` on a file containing sensitive data — every user can read it.
- `*PUBLIC *ALL` on anything — every user can do anything.
- `*PUBLIC *USE` on a program that adopts owner authority — privilege
  escalation vector.

## Schema, library, collection — same thing

IBM uses the three terms interchangeably across docs:
- **Library**: the OS-level term (`CRTLIB`, `DLTLIB`).
- **Schema**: the SQL term (`CREATE SCHEMA`, `DROP SCHEMA`).
- **Collection**: the legacy DB2/400 term, mostly historical.

A "schema" in IBM i is a library that also has a journal and a few other
SQL-affordance objects auto-created. For exploration purposes, treat them
as one concept.

## Quoted identifiers

```sql
SELECT * FROM MYLIB.CUSTMAST    -- name becomes CUSTMAST
SELECT * FROM "mylib"."Custmast" -- looking for lowercase "Custmast"
```

- Unquoted names upper-fold to all-caps.
- Quoted names are case-sensitive and may include 30 chars (long SQL
  names go up to 128 chars but only when quoted).
- Mixed quoting in one query is a common bug. If a query fails with
  `SQL0204`, check whether the name was unintentionally quoted somewhere.

## Members in physical files

RPG-era physical files can hold multiple **members**. Each member is a
separate data set. SQL hides this by default — `SELECT * FROM MYLIB.MYFILE`
reads the first member only.

To access a specific member:
```sql
SELECT * FROM MYLIB.MYFILE_MBR  -- requires creating an alias first
```
or via DDS:
```
DSPPFM FILE(MYLIB/MYFILE) MBR(JANUARY)
```

If a describe shows a file but a `SELECT ... FETCH FIRST 10 ROWS ONLY`
returns nothing, suspect a multi-member file. Check via:
```sql
SELECT * FROM QSYS2.SYSPARTITIONSTAT
WHERE TABLE_SCHEMA = 'MYLIB' AND TABLE_NAME = 'MYFILE';
```

## Object types you'll encounter

- `*FILE` — physical files (tables), logical files (views/indexes), display
  files, printer files. Distinguish via `FILE_TYPE` column.
- `*PGM` — programs (RPG, COBOL, CLLE, SQLRPGLE).
- `*SRVPGM` — service programs (shared libraries).
- `*USRPRF` — user profiles.
- `*DTAARA` — data areas (small persistent key-value storage).
- `*OUTQ` — output queues (spool/printer queues).
- `*JOBQ` — job queues.
- `*SBSD` — subsystem descriptions (job runtime environments).
- `*JRN` / `*JRNRCV` — journals and journal receivers.

Discover what's in a library:
```sql
SELECT OBJNAME, OBJTYPE, OBJOWNER, LAST_USED_TIMESTAMP
FROM TABLE(QSYS2.OBJECT_STATISTICS('MYLIB', '*ALL'))
ORDER BY LAST_USED_TIMESTAMP DESC;
```

## Common QSYS2 / SYSIBM / SYSTOOLS conventions

- **`QSYS2`** — IBM-provided SQL services (the modern surface). Most useful
  starting point for any system inspection.
- **`SYSIBM`** — DB2-family SQL standard catalog views (less IBM-i-specific).
- **`SYSTOOLS`** — older utility procedures and example services.

When `QSYS2.SERVICES_INFO` lists a service in another schema, qualify it
explicitly when calling. Don't rely on `*LIBL` finding it.
