# System profiles: `ibmi system`, `ibmi config`

## Adding a profile

```bash
ibmi system add dev \
  --host acmedev.example.com \
  --user DEVUSER \
  --password '${ACMEDEV_PASS}' \
  --read-only \
  --description 'Shared dev system'
ibmi system test dev
ibmi system default dev
```

- `--password` takes a literal or an `${ENV_VAR}` reference that is expanded at run time; `--host` and `--user` expand references the same way. Use the reference form: a literal lands in the config file in plain text. Single-quote it so the shell does not expand it first.
- `--port` is the Mapepire port, 8076 by default.
- `--read-only` blocks writes on this profile even when a command passes `--no-read-only`. Set it on any profile for a system you cannot afford to change.
- `--default-schema` is recorded on the profile, but 0.6.x does not apply it to queries. Qualify table names.

`system add` writes the user config. A `.ibmi/config.yaml` at or above the working directory adds profiles for that tree, and replaces a user-config profile of the same name. Keep its passwords as `${ENV_VAR}` references too.

## Which system a command hits

1. `--system <name>`
2. `IBMI_SYSTEM`
3. the configured default (`ibmi system default <name>`)
4. the only profile, when exactly one exists
5. `DB2i_HOST`, `DB2i_USER`, `DB2i_PASS` (and `DB2i_PORT`) from the environment, as a profile named `env`

`ibmi config show` lists each active value with the file it came from, which answers "why is it connecting there?". `ibmi system config-path` prints the user and project config paths.

## Other subcommands

`ibmi system list`, `show <name>`, `remove <name>`, and `test --all` for every profile. `ibmi system <command> --help` has the details.
