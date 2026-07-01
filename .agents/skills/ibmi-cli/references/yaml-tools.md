# YAML-defined tools — `tool`, `tools`, `toolsets`

The ibmi CLI can run predefined parameterized SQL tools declared in YAML. The same YAML files feed the ibmi-mcp-server, so running them from the CLI gives identical results to an agent invocation.

## The `--tools` flag is mandatory

`ibmi tool`, `ibmi tools`, and `ibmi toolsets` all need a YAML source. If you omit `--tools` you get:

```
No tools path specified. Use --tools <path> to specify YAML tool file(s) or directory.
```

`--tools` is a **global** flag (sits before the subcommand) and accepts:
- A single YAML file: `--tools ./my_tool.yaml`
- A directory: `--tools ./tools/`
- Comma-separated mix: `--tools ./a.yaml,./b.yaml,./dir/`

In this repo the canonical location is `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/tools/` — all `*.yaml` files there load together.

## `ibmi toolsets` — list toolsets

A toolset groups related tools (e.g. `performance`, `daily_health`).

```bash
ibmi --tools /Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/tools toolsets
```

## `ibmi tools` — list tools

```
ibmi tools [--toolset <name>]
ibmi tools show <name>
```

```bash
# Every tool loaded from the YAML path
ibmi --tools ./tools tools

# Only tools in a toolset
ibmi --tools ./tools tools --toolset performance

# Detailed info for one tool (parameters, SQL, metadata)
ibmi --tools ./tools tools show top_cpu_consumers
```

## `ibmi tool <name>` — run a tool

```
ibmi tool <name> [--dry-run]
```

- `--dry-run` — print the resolved SQL and bound parameters without executing. Useful for debugging parameter substitution and for lifting the SQL into `ibmi sql` for tweaks.

```bash
# Run it
ibmi --tools ./tools --format markdown tool system_status_basic

# See what it would run
ibmi --tools ./tools tool system_status_basic --dry-run
```

Parameter binding: tool-specific parameters are typically passed as extra positional arguments or via environment — check `ibmi tools show <name>` for the parameter contract of a specific tool before running it.

## When to prefer YAML tools over raw SQL

- The tool is a canonical, reviewed query (don't reinvent it).
- You want the same semantics the ibmi-mcp-server exposes to Ixora agents.
- The tool abstracts a gnarly system-catalog join (performance, active-jobs, storage analyses).

Write ad-hoc `ibmi sql` when exploring; promote a recurring query to a YAML tool once it's stable.
