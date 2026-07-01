# Config and system management — `ibmi config`, `ibmi system`

## System selection

Every subcommand targets one IBM i system. Resolution order:

1. `--system <name>` CLI flag (global, sits before the subcommand)
2. `IBMI_SYSTEM` environment variable
3. Config default (`ibmi system default <name>`)

```bash
ibmi --system oss schemas --limit 5
IBMI_SYSTEM=oss ibmi schemas --limit 5
```

## `ibmi config show`

```
ibmi config show
```

Prints every active config value alongside the file that supplied it (`environment`, `user` config, or a project config). Useful for debugging "why is the CLI hitting the wrong host?"

Sample output structure: a list of `{PROPERTY, VALUE, SOURCE}` rows covering the loaded config file(s), the current default system, every configured system, and any `DB2i_*` env vars. Passwords are masked.

## `ibmi system` subcommands

```
ibmi system list
ibmi system show <name>
ibmi system add <name> [--host <host>] [--port <port>] [--user <user>] [--password <password>] [--description <desc>] [--read-only] [--default-schema <schema>]
ibmi system remove <name>
ibmi system default <name>
ibmi system test [name] [--all]
ibmi system config-path
```

### `list` / `show`

```bash
ibmi system list
ibmi system show dev
```

### `add`

```bash
ibmi system add dev \
  --host common1.iinthecloud.com \
  --port 8076 \
  --user ashedivy \
  --password '${MY_IBMI_PASS}' \
  --default-schema TOYSTORE \
  --description 'Shared dev box'
```

Flag notes:
- `--port <port>` — Mapepire port, defaults to `8076`.
- `--password <password>` — accepts a literal password **or** an `${ENV_VAR}` reference that the CLI will resolve at call time. Prefer the env-var form — don't stash plaintext passwords in config.
- `--read-only` — system-wide write block. Even `ibmi sql --no-read-only` is refused on a system marked read-only. Safe default for production.
- `--default-schema <schema>` — sets the SQL search path for this system.

### `remove` / `default`

```bash
ibmi system remove old-dev
ibmi system default dev
```

### `test` — connectivity check

```bash
# Test the default system
ibmi system test

# Test a named system
ibmi system test oss

# Test every configured system
ibmi system test --all
```

Reports pass/fail and round-trip timing. Use after `system add` to confirm the profile works before running real queries.

### `config-path`

```bash
ibmi system config-path
```

Prints the file paths the CLI reads (typically `~/.ibmi/config.yaml` for user config). Use when you need to edit YAML directly or wire the file into a secret manager.
