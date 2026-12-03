---
name: ibmi-cli
description: Explore and query an IBM i from the shell with the `ibmi` CLI (@ibm/ibmi-cli), a host-side dev tool with its own system profiles. List schemas or libraries, list tables, describe columns, generate DDL, find dependent indexes, views and keys, validate or run SQL against Db2 for i, run the repo's tools/*.yaml SQL tools outside an agent, and manage `ibmi system` profiles. Use when the user says "list tables in LIBRARY", "what's in schema X", "show columns of TABLE", "run this SQL on the IBM i", "generate DDL", "validate this SQL", "try the tool YAML", or mentions the ibmi CLI. To read the IBM i as a stored Ixora connection, the way an agent does, use `ixora explore` (use-ixora skill) instead.
metadata:
  internal: true
---

# ibmi CLI

`ibmi` queries an IBM i over Mapepire using the system profiles in its own config: `~/.ibmi/config.yaml`, overridden profile by profile by the nearest `.ibmi/config.yaml` at or above the working directory. The Ixora platform never calls it: agents reach the IBM i in-process through `IBMiToolkit` (`agents/tools/ibmi/`), as the connection their profile slot is bound to.

## `ibmi` or `ixora explore`

- `ibmi`: shell exploration with your own credentials, independent of any running stack. It can write (`--no-read-only`) and it runs `tools/*.yaml` directly.
- `ixora explore`: read-only, through a running Ixora instance, as one of your stored connections. Its reads match what an agent bound to that connection sees: the same user profile, library list and JDBC options, with `access` capped at `read call`. Prefer it when building or debugging an agent.

## Before the first query

```bash
ibmi --version        # this skill was checked against 0.6.1
ibmi system list      # configured profiles and the default
ibmi system test      # connectivity and latency for the default profile
```

With no profile configured, read [references/config-and-systems.md](references/config-and-systems.md) and ask the user for the host and user profile. Never put a password on the command line in plain text.

## Exploring a library

Work top-down and stop when you have what the task needs:

```bash
ibmi --format markdown schemas --filter 'ACME%'
ibmi --format markdown tables ACMEDEV
ibmi --format markdown columns ACMEDEV ORDERS
ibmi --format markdown sql "SELECT * FROM ACMEDEV.ORDERS FETCH FIRST 5 ROWS ONLY"
ibmi --format markdown related ACMEDEV ORDERS            # indexes, views, triggers, keys
ibmi describe ACMEDEV.ORDERS,ACMEDEV.CUSTOMERS --type TABLE
```

`ibmi <command> --help` lists every flag. Global flags (`--system`, `--format`, `--tools`, `--stream`, `--watch <s>`, `--output <file>`) work before or after the subcommand.

## Output

`--format markdown` gives pipe tables, the easiest form to read in a transcript. Use `--format json` (or `--raw`) with `jq` in scripts; the envelope is `{ok, data, meta}`, and `meta.hasMore` says a page was truncated. `--stream` emits NDJSON, one row per line.

## Gotchas

- Output is JSON whenever stdout is not a terminal, which includes a coding agent's shell. Pass `--format markdown` to get tables.
- `schemas` hides `Q*` and `SYS*` schemas. `--filter 'QSYS%'` returns nothing without `--system-schemas`.
- `schemas` and `tables` return 50 rows by default. Page with `--limit` and `--offset`, or narrow `--filter`.
- Names are matched as stored, which is usually uppercase. Pass the exact case for a library created with a delimited name.
- `ibmi sql` is read-only by default; a write needs `--no-read-only`, and a profile added with `--read-only` refuses writes even then. Get the user's go-ahead before any write.
- `describe` takes one comma-separated argument (`LIB.A,LIB.B`), and `--type` defaults to `TABLE`: pass `--type VIEW`, `INDEX`, `PROCEDURE` and so on for other objects.
- `validate` takes the statement as one argument and has no `--file`. `sql --dry-run` prints the statement without running it.
- Exit codes are semantic: 2 usage, 3 SQL error, 4 refused by read-only, 5 authentication. 1 covers connection and other failures.

## References

- [references/config-and-systems.md](references/config-and-systems.md): read when adding, changing or testing a profile, or when `ibmi` connects to the wrong host.
- [references/yaml-tools.md](references/yaml-tools.md): read when running or debugging a tool from `tools/*.yaml`.
