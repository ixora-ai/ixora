# Toolbox example agents

These four agents use the `ixora/v3` manifest, in which an agent declares its database connections under `sources`. A source of `type: ibmi` runs natively over Mapepire, and every other type runs through MCP Toolbox for Databases. Each agent has three to five parameterized SQL tools of its own and attaches Toolbox's ready-made tools for its database under `prebuilt`.

| Example | Database | Its own tools | Prebuilt tools |
|---|---|---|---|
| [postgres-sales](postgres-sales) | Postgres `shop` on the demo stack | `top_customers`, `category_revenue`, `sales_by_month`, `order_detail`, `whoami`, and `flag_order`, which writes and pauses for approval | `data`, `monitor` and `health` toolsets |
| [mysql-support](mysql-support) | MySQL `support` on the demo stack | `waiting_tickets`, `agent_performance`, `customer_tickets`, `ticket_history`, `tickets_by_status`, `whoami` (in `tools/tickets.yaml`) | `data` and `monitor` toolsets, with `execute_sql` pausing for approval |
| [sqlite-inventory](sqlite-inventory) | SQLite file on the demo stack | `low_stock`, `item_stock`, `recent_movements`, `warehouse_summary` | `list_tables` (`execute_sql` is excluded) |
| [ibmi-employees](ibmi-employees) | Db2 for i `SAMPLE` schema on your IBM i | `department_headcount`, `hired_between`, `project_staffing`, `manager_reports` | `employee_information` toolset |

A source either names a stored connection or carries its own document. A named source is `{type, connection: <name>}`: it runs on the connection of that name that `ixora connections add` stored, which is your own personal connection if you have one of that name and the instance connection otherwise. `postgres-sales` and `sqlite-inventory` work this way. An inline source, such as the one in `mysql-support`, holds the whole document, and the agent gets its own connection for it when it is applied.

Passwords never sit in a manifest. A stored connection keeps its password in the instance's vault. An inline source names its password as `${NAME}`, and `ixora agents apply` reads the value from your environment (or prompts for it on a terminal) and stores it in the vault.

## What limits an agent

Two things decide what an agent can do. The manifest decides which sources, tools and prebuilt toolsets it has, which tools are left off (`exclude`) and which pause for approval (`confirm`). The database login decides everything else, because the read-only session setting Ixora adds for `access: read_only` (the default) is a connection default that SQL can change. So the Postgres and MySQL agents use read-only logins, and a write sent through the prebuilt `execute_sql` is refused by the database. The one write tool, `flag_order`, runs on a second source, `shop_rw`, which names a connection with the owner login and `access: read_write`, and it is marked `confirm: true`. Beside `connection:`, `access` may only narrow the connection's access: `read_write` on a `read_only` connection is refused.

`sqlite-inventory` leaves `execute_sql` off. On SQLite it can `ATTACH` another file and write to it, whatever the read-only setting says, and the API process can write files.

## Run them on the demo stack

Start the stack first, and create its identities, member logins and connections, as [`dev/ixora-tb/README.md`](../../dev/ixora-tb/README.md) describes. Each agent below is applied by the identity the demo gives it, through `dev/ixora-tb/tb <identity>`, which runs the `ixora` CLI signed in as that identity. Run each block from the repository root.

To see which prebuilt toolsets a source type offers, and the tools in each:

```bash
dev/ixora-tb/tb alice agents prebuilt
dev/ixora-tb/tb alice agents prebuilt postgres
```

### postgres-sales

`alice` applies it. Its source `shop` runs on the instance connection `shop_ro`, and `shop_rw` on alice's personal connection `shop_rw`. Applying the agent makes alice's connection usable by everyone who may run the agent, so `apply` asks her to confirm that lend; `--yes` confirms it without the prompt.

```bash
dev/ixora-tb/tb alice agents diff examples/toolbox/postgres-sales
dev/ixora-tb/tb alice agents apply examples/toolbox/postgres-sales --yes
dev/ixora-tb/tb alice agents sources postgres-sales
dev/ixora-tb/tb alice agents sources check postgres-sales
dev/ixora-tb/tb alice agents call postgres-sales top_customers -p limit=3
dev/ixora-tb/tb alice agents call postgres-sales whoami
dev/ixora-tb/tb alice agents call postgres-sales category_revenue -p start_date=2026-04-01 -p end_date=2026-06-30
dev/ixora-tb/tb alice agents run postgres-sales 'Who are our top 3 customers by revenue?'
dev/ixora-tb/tb alice agents run postgres-sales 'Flag order 12 for review: the address looks wrong.'   # pauses for approval
```

`postgres-sales` and `mysql-support` set `allow_override: true`, which lets a person who runs the agent name a connection of their own for a source, for one run, with `agents run <agent> '…' --connection <source>=<name>`. The connection must have the source's type, and while the run lasts that source's calls sign on as the connection's login, never with wider access than the source was applied with. Each agent has a `whoami` tool that shows which login a run uses:

```bash
dev/ixora-tb/tb bob agents run postgres-sales 'Which login do you run as? Call whoami.' --connection shop=my_shop
dev/ixora-tb/tb bob agents run mysql-support 'Which login do you run as? Call whoami.' --connection support=my_support
```

The first run's `whoami` returns `shop_member` and the second's `support_member@%`, where the same runs without `--connection` return `shop_ro` and `support_ro@%`.

Another member cannot name alice's connection. `bob` applying a copy of the manifest gets `source_connection_not_found` for `shop_rw` and maps that source to a connection of his own with `--connection shop_rw=my_shop`.

### mysql-support

`bob` applies it. Its source `support` is inline, so `apply` reads the password from the environment and the agent gets its own connection.

```bash
export SUPPORT_RO_PASSWORD=support-ro-pass
dev/ixora-tb/tb bob agents diff examples/toolbox/mysql-support
dev/ixora-tb/tb bob agents apply examples/toolbox/mysql-support
dev/ixora-tb/tb bob agents sources mysql-support
dev/ixora-tb/tb bob agents call mysql-support waiting_tickets
dev/ixora-tb/tb bob agents call mysql-support ticket_history -p ticket_id=1
dev/ixora-tb/tb bob agents run mysql-support 'How many tickets are open or pending, by priority?'
```

The password is the demo value from `dev/ixora-tb/tb.env.example`, where it has a `TB_` prefix.

### sqlite-inventory

`admin` applies it, because only an admin may apply an agent with a SQLite source, inline or named. Its source runs on the instance connection `inventory`. Build the file first with `uv run python dev/ixora-tb/seed/make_sqlite.py`. A member such as `alice` can run the agent but cannot apply it.

```bash
dev/ixora-tb/tb admin agents diff examples/toolbox/sqlite-inventory
dev/ixora-tb/tb admin agents apply examples/toolbox/sqlite-inventory
dev/ixora-tb/tb admin agents sources sqlite-inventory
dev/ixora-tb/tb alice agents call sqlite-inventory low_stock -p warehouse_code=WH-DEN
dev/ixora-tb/tb alice agents call sqlite-inventory item_stock -p sku=ITM-007
dev/ixora-tb/tb alice agents run sqlite-inventory 'Which items are below their reorder point in WH-DEN?'
```

The expected answers to these questions are in [`dev/ixora-tb/README.md`](../../dev/ixora-tb/README.md#expected-answers).

### ibmi-employees

This agent runs against your own IBM i, not the demo stack. Create the sample schema there with `CALL QSYS.CREATE_SQL_SAMPLE('SAMPLE')`, then set `host` and `user` in `agent.yaml` to your system and a user profile that can read `SAMPLE`. On the first apply the CLI shows the server's certificate fingerprint and asks you to trust it; `--trust hr=sha256:…` pins it without the prompt.

```bash
export IBMI_PASSWORD='…'
ixora --url http://127.0.0.1:48000 agents diff examples/toolbox/ibmi-employees
ixora --url http://127.0.0.1:48000 agents apply examples/toolbox/ibmi-employees
ixora --url http://127.0.0.1:48000 agents sources check ibmi-employees
ixora --url http://127.0.0.1:48000 agents run ibmi-employees 'Which department has the most employees, and who manages it?'
```

Its own tools are `ibmi-sql` tools, which run natively and are not Toolbox tools, so `agents call` does not apply to them.
