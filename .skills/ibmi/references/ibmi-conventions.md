# IBM i conventions

Naming, library lists, authority and file members: the IBM i behaviors
that most often make a correct-looking query or command miss.

## Two names for every SQL object

Each table, view and index has an SQL name (up to 128 characters) and a
system name (up to 10). Generated system names number up in creation
order: the next long `CURRE...` table after `CURRE00001` gets
`CURRE00002`, so the number says nothing about which table it is.

- SQL accepts either name. CL commands, object locks, authority and
  `OBJECT_STATISTICS` use the system name.
- `QSYS2.SYSTABLES` carries both (`TABLE_NAME`, `SYSTEM_TABLE_NAME`), and
  `QSYS2.SYSCOLUMNS2` carries both for columns (`COLUMN_NAME`,
  `SYSTEM_COLUMN_NAME`).

```sql
SELECT TABLE_SCHEMA, TABLE_NAME, SYSTEM_TABLE_NAME, TABLE_TYPE
FROM QSYS2.SYSTABLES
WHERE TABLE_NAME LIKE '%CUSTOMER%' OR SYSTEM_TABLE_NAME LIKE 'CUSTO%'
FETCH FIRST 50 ROWS ONLY
```

## Library list

`*LIBL` resolves unqualified names, per job. Here the job is a pooled
server job whose library list comes from the connection's JDBC options
and the profile's job description, not from the user's 5250 session. A
query that works for the user interactively can fail or read a different
library here. Qualify SQL names as `MYLIB.CUSTMAST` and CL parameters as
`FILE(MYLIB/CUSTMAST)`.

Schema, library and collection name the same thing.

## `*PUBLIC` authority

`*PUBLIC` is the authority for every user not otherwise listed on the
object. New objects take it from the library's `CRTAUT` attribute, which
defaults to the `QCRTAUT` system value, shipped as `*CHANGE`. Data is
therefore often readable and changeable by everyone. Check actual
authority instead of assuming:

```sql
SELECT AUTHORIZATION_NAME, OBJECT_AUTHORITY, DATA_READ, DATA_UPDATE
FROM QSYS2.OBJECT_PRIVILEGES
WHERE SYSTEM_OBJECT_SCHEMA = 'MYLIB' AND SYSTEM_OBJECT_NAME = 'CUSTMAST'
  AND OBJECT_TYPE = '*FILE'
```

Combinations worth flagging: `*PUBLIC *ALL` on anything, `*PUBLIC *CHANGE`
or `*USE` on a file with sensitive data, and `*PUBLIC *USE` on a program
that adopts its owner's authority. A full authority audit belongs to the
Security Agent when one is available.

## Members

A physical file can hold several members, each a separate set of rows.
SQL reads the first member. `QSYS2.SYSPARTITIONSTAT` lists the members
(`TABLE_PARTITION`) with their row counts. Reading another member takes
an alias (`CREATE ALIAS ... FOR MYLIB.MYFILE(JANUARY)`), which is a write,
so on a read-only connection report the member layout and stop there.

## Where services live

- `QSYS2`: IBM i SQL services and catalog views. Start here.
- `SYSTOOLS`: IBM-provided utility functions and examples, for example
  `SYSTOOLS.RELATED_OBJECTS` and `SYSTOOLS.GROUP_PTF_CURRENCY`.
- `SYSIBM`, `SYSIBMADM`: cross-platform Db2 catalog and admin views.

`QSYS2.SERVICES_INFO` records the schema of each service; call it with
that schema, not through the library list.
