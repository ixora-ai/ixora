# Error diagnosis

Explaining an SQLSTATE, SQLCODE or IBM i message ID from a tool result or
from output the user pastes.

## Decode

| You have | Use |
|---|---|
| An SQLCODE (`-204`, shown in joblogs as `SQL0204`) | `sqlcode_info(sqlcode=-204)`: message text with `&1`, `&2` tokens, plus cause and recovery |
| An SQLSTATE (`42704`) | `sqlstate_info(sqlstate='42704')`; if it fails, the class table below |
| A `CPF`, `CPD`, `MCH` or other message ID | The joblog's `MESSAGE_SECOND_LEVEL_TEXT` if you have the job; otherwise `query_web` with the bare ID and "IBM i" |
| Only a description | `query_web`, then confirm on the system where you can |

Fill the `&1`, `&2` tokens from the user's actual message: object,
library, type. A failed toolkit call carries the codes in
`error.details.sql_state` and `error.details.sql_rc`.

## SQLSTATE classes

| Class | Meaning |
|---|---|
| 01 | Warning |
| 02 | No data |
| 07 | Dynamic SQL error |
| 08 | Connection exception |
| 21 | Cardinality violation (a subquery returned more than one row) |
| 22 | Data exception: conversion, overflow, bad date |
| 23 | Constraint violation |
| 24 | Invalid cursor state |
| 42 | Syntax or access rule violation, including authority |
| 55 | Object not in the required state |
| 57 | Resource not available, including lock timeouts |
| 58 | System error |

## Frequent codes

| SQLCODE | Meaning | Usual cause |
|---|---|---|
| -104, -199 | Token not valid or not expected | Syntax from another database |
| -204 | Object not found | Wrong library, long versus system name, or no authority |
| -206 | Column not found | Column absent on this release |
| -302, -404 | Conversion error or value too long | Character data in a numeric field, invalid date, oversized value |
| -551, -552 | Not authorized | The profile lacks object or special authority |
| -811 | More than one row | A scalar subquery matched several rows |
| -913 | Row or object in use | Another job holds a lock (see `job-investigation.md`) |
| -7008 | Not valid for operation | Often a file that is not journaled, used under commitment control |

A negative SQLCODE is an error, a positive one a warning, and `+100`
means no rows. Db2 for i codes differ from Db2 for LUW; prefer IBM i
sources.

## Output

Lead with the code and its plain meaning, then the specific cause in the
user's context (which object, which statement), the fix, and how to keep
it from recurring. Cite `query_web` sources.
