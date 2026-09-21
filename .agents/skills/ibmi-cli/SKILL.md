---
name: ibmi-cli
description: Query and explore IBM i systems from the shell using the ibmi command-line tool. Use whenever the user wants to list schemas/libraries, list tables or views in a library, describe columns of an IBM i table, run SQL against Db2 for i, validate SQL syntax, generate DDL for an IBM i object, find related objects (indexes, views, triggers, foreign keys), run YAML-defined ibmi tools, manage IBM i system connections, or inspect CLI config. Triggers on phrases like "list tables in LIBRARY X", "what's in schema Y", "show columns of TABLE", "run SQL on the IBM i", "generate DDL for LIBRARY.TABLE", "validate this SQL", "explore this library end to end", "find indexes on this file", "ibmi CLI", "ibmi schemas", "ibmi sql", "ibmi tables", "ibmi describe", or any shell-based IBM i exploration where the user is not working inside the Ixora Python app.
---

# ibmi CLI

## Overview

`ibmi` is a Node-based CLI (v0.5.1) for querying and exploring IBM i systems over Mapepire. It wraps Db2 for i catalog views into shell-friendly subcommands (schemas, tables, columns, describe, validate, sql) and can also run YAML-defined tools against a configured system.

## When NOT to use this skill

Inside the Ixora Python app, agents never shell out to this CLI: the platform runs every IBM i tool call in-process through `IBMiToolkit` (`agents/tools/ibmi/`) over Mapepire, with per-request auth wired into AgentOS, and the API image does not bundle the `ibmi` binary. `ibmi` is a **host-side dev tool**. This skill is for **interactive shell usage** and **agent-builder workflows** where the user is driving the terminal, exploring a library by hand, or wants to pipe output into other shell commands.

## Quick workflow — explore a new library

```bash
# 1. List libraries matching a pattern
ibmi --format markdown schemas --filter 'TOY%'

# 2. List tables/views/files in that library
ibmi --format markdown tables TOYSTORE

# 3. Inspect columns of a specific table
ibmi --format markdown columns TOYSTORE PRODUCT

# 4. Sample a few rows
ibmi --format markdown sql "SELECT * FROM TOYSTORE.PRODUCT FETCH FIRST 5 ROWS ONLY"

# 5. Generate DDL if you need the full definition
ibmi describe TOYSTORE.PRODUCT --type TABLE

# 6. See what depends on the table
ibmi --format markdown related TOYSTORE PRODUCT
```

## Output formats

- `--format markdown` — pipe-table with a `[system] host · N rows · timing` footer. **Best for Claude to read and reason about.** Use this by default when piping output back for analysis.
- `--format json` (or `--raw`) — structured `{ok, data, meta}` envelope. Use for programmatic follow-up or `jq`.
- `--format csv` — spreadsheet-friendly export.
- `--format table` — default TTY-pretty table. `ibmi` auto-switches to JSON when stdout is not a TTY, so pass `--format table` or `--format markdown` explicitly when capturing output.

Other global flags: `--system <name>` (override target), `--stream` (NDJSON one-row-per-line), `--watch <seconds>` (re-run on an interval), `--output <path>` (write to file), `--no-color`.

## Subcommand reference

| Subcommand | One-liner | Deep reference |
|---|---|---|
| `schemas` | List libraries, filter by SQL LIKE pattern, paginate | [references/schema-exploration.md](references/schema-exploration.md) |
| `tables <schema>` | List tables/views/physical files in a library | [references/schema-exploration.md](references/schema-exploration.md) |
| `columns <schema> <table>` | Column metadata for one table | [references/schema-exploration.md](references/schema-exploration.md) |
| `related <library> <object>` | Find dependent indexes/views/triggers/foreign keys | [references/schema-exploration.md](references/schema-exploration.md) |
| `describe <objects>` | Generate DDL (TABLE, VIEW, INDEX, PROCEDURE, etc.) | [references/schema-exploration.md](references/schema-exploration.md) |
| `sql [statement]` | Run SQL; supports `--file`, `--limit`, `--dry-run`, `--no-read-only` | [references/running-sql.md](references/running-sql.md) |
| `validate <sql>` | Parse SQL and verify referenced objects exist | [references/running-sql.md](references/running-sql.md) |
| `tool <name>` | Run a YAML-defined tool (requires `--tools <path>`) | [references/yaml-tools.md](references/yaml-tools.md) |
| `tools [show <name>]` | List or inspect YAML tools | [references/yaml-tools.md](references/yaml-tools.md) |
| `toolsets` | List toolsets bundled in the loaded YAML | [references/yaml-tools.md](references/yaml-tools.md) |
| `config show` | Show active config with per-value source file | [references/config-and-systems.md](references/config-and-systems.md) |
| `system list/show/add/remove/default/test/config-path` | Manage connection profiles | [references/config-and-systems.md](references/config-and-systems.md) |
| `completion [bash\|zsh\|fish]` | Emit shell completion script | — |

## Common pitfalls

- **`ibmi schemas` hides system schemas by default.** Filters like `--filter 'Q%'` return nothing unless you also pass `--system-schemas`. Use real user libraries (e.g. `SAMPLE`, `TOYSTORE`) when testing.
- **Object and column names are case-sensitive as stored.** IBM i usually stores names uppercase, so `ibmi columns toystore product` works — but if a library was created with delimited identifiers, pass the exact case.
- **`tool`/`tools`/`toolsets` require `--tools <path>`.** Without it you get `No tools path specified. Use --tools <path>...`. Point `--tools` at a YAML file or a directory (comma-separated paths are allowed). In this repo, `tools/` at the repo root is the canonical location.
- **Default is read-only.** `ibmi sql` runs with `--read-only` on by default. To execute INSERT/UPDATE/DELETE/DDL from the CLI, add `--no-read-only`. Per-system read-only flags (set via `ibmi system add --read-only`) also block mutations regardless of CLI flag.
- **Output becomes JSON when piped.** When stdout is not a TTY (pipes, `$(...)`, redirection) the default format flips to JSON even without `--raw`. Force the format explicitly with `--format markdown` or `--format table` when you want rendered output captured.
- **System selection priority:** `--system <name>` flag → `IBMI_SYSTEM` env var → config default (set via `ibmi system default <name>`).
- **`describe` takes a comma-separated list** of `LIBRARY.OBJECT` tokens in a single positional argument, not repeated flags. Example: `ibmi describe MYLIB.TAB1,MYLIB.TAB2 --type TABLE`.
- **Rate-limit pagination.** `schemas` and `tables` default to `--limit 50`. When the footer says "(more available)" use `--limit` / `--offset` or tighten `--filter`.
