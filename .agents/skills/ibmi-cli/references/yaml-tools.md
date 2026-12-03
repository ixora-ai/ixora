# YAML SQL tools: `toolsets`, `tools`, `tool`

`tools/*.yaml` holds the platform's parameterized SQL tools. Agents reach them through `IBMiToolkit`'s `list_tools` / `describe_tool` / `run_tool`; `ibmi` can run the same YAML directly, which is the quickest way to check a tool's SQL and parameters while editing it.

```bash
ibmi --tools tools --format markdown toolsets                          # toolsets and tool counts
ibmi --tools tools --format markdown tools --toolset job_management    # tools in one toolset
ibmi --tools tools tools show get_job_info                             # parameters and SQL
ibmi --tools tools tool get_job_info --job-name '123456/QUSER/QZDASOINIT' --dry-run
ibmi --tools tools --format markdown tool get_job_info --job-name '123456/QUSER/QZDASOINIT'
```

`--tools` takes a file, a directory, or a comma-separated list of both. Without it, the three commands fail with "No tools path specified".

## Gotchas

- Tool parameters are options named after the YAML parameter with underscores turned into hyphens: `job_name` is `--job-name`. `tools show <name>` lists them and which are required.
- `--dry-run` prints the tool's SQL, with its `:name` placeholders, and the parameter values it would bind, without connecting. Use it to check parameter parsing, or to copy the SQL into `ibmi sql` for experiments.
- `ibmi` runs a tool as its own profile's user. An agent runs it as the connection its profile slot is bound to, with that connection's JDBC options. Different authorities give different rows or errors. To reproduce an agent's result, fill the values into the tool's SQL (from `--dry-run`) and run it as that connection: `ixora explore -c <connection> sql -- "$(cat stmt.sql)"`. `explore sql` accepts only `SELECT`, `WITH` and `VALUES`; see `ixora explore sql --help` for quoting.
