# Toolbox example agents

These four agents use the `ixora/v3` manifest, in which an agent carries its own database connections under `sources`. A source of `type: ibmi` runs natively over Mapepire, and every other type runs through MCP Toolbox for Databases. Each agent has three to five parameterized SQL tools of its own and attaches Toolbox's ready-made tools for its database under `prebuilt`.

| Example | Database | Its own tools | Prebuilt tools |
|---|---|---|---|
| [postgres-sales](postgres-sales) | Postgres `shop` on the demo stack | `top_customers`, `category_revenue`, `sales_by_month`, `order_detail`, and `flag_order`, which writes and pauses for approval | `data`, `monitor` and `health` toolsets |
| [mysql-support](mysql-support) | MySQL `support` on the demo stack | `waiting_tickets`, `agent_performance`, `customer_tickets`, `ticket_history`, `tickets_by_status` (in `tools/tickets.yaml`) | `data` and `monitor` toolsets, with `execute_sql` pausing for approval |
| [sqlite-inventory](sqlite-inventory) | SQLite file on the demo stack | `low_stock`, `item_stock`, `recent_movements`, `warehouse_summary` | `list_tables` (`execute_sql` is excluded) |
| [ibmi-employees](ibmi-employees) | Db2 for i `SAMPLE` schema on your IBM i | `department_headcount`, `hired_between`, `project_staffing`, `manager_reports` | `employee_information` toolset |

Passwords never sit in a manifest. A source names its password as `${NAME}`, and `ixora agents apply` reads the value from your environment (or prompts for it on a terminal) and stores it in the instance's vault.

## What limits an agent

Two things decide what an agent can do. The manifest decides which sources, tools and prebuilt toolsets it has, which tools are left off (`exclude`) and which pause for approval (`confirm`). The database login decides everything else, because the read-only session setting Ixora adds for `access: read_only` (the default) is a connection default that SQL can change. So the Postgres and MySQL agents use read-only logins, and a write sent through the prebuilt `execute_sql` is refused by the database. The one write tool, `flag_order`, runs on a second source, `shop_rw`, which uses the owner login with `access: read_write`, and it is marked `confirm: true`.

`sqlite-inventory` leaves `execute_sql` off. On SQLite it can `ATTACH` another file and write to it, whatever the read-only setting says, and the API process can write files.

## Run them on the demo stack

Start the stack first, as [`dev/ixora-tb/README.md`](../../dev/ixora-tb/README.md) describes. Then run each block below from the repository root, in one shell session, because `apply` reads the passwords from the variables that the `export` line sets. The values are the demo passwords from `dev/ixora-tb/tb.env.example` (there under a `TB_` prefix). Every command names the stack with `--url`, and the stack needs no sign-in.

To see which prebuilt toolsets a source type offers, and the tools in each:

```bash
ixora --url http://127.0.0.1:48000 agents prebuilt
ixora --url http://127.0.0.1:48000 agents prebuilt postgres
```

### postgres-sales

```bash
export SHOP_RO_PASSWORD=shop-ro-pass SHOP_PASSWORD=shop-owner-pass
ixora --url http://127.0.0.1:48000 agents diff examples/toolbox/postgres-sales
ixora --url http://127.0.0.1:48000 agents apply examples/toolbox/postgres-sales
ixora --url http://127.0.0.1:48000 agents sources postgres-sales
ixora --url http://127.0.0.1:48000 agents sources check postgres-sales
ixora --url http://127.0.0.1:48000 agents call postgres-sales top_customers -p limit=3
ixora --url http://127.0.0.1:48000 agents call postgres-sales category_revenue -p start_date=2026-04-01 -p end_date=2026-06-30
ixora --url http://127.0.0.1:48000 agents run postgres-sales 'Who are our top 3 customers by revenue?'
ixora --url http://127.0.0.1:48000 agents run postgres-sales 'Flag order 12 for review: the address looks wrong.'   # pauses for approval
```

### mysql-support

```bash
export SUPPORT_RO_PASSWORD=support-ro-pass
ixora --url http://127.0.0.1:48000 agents diff examples/toolbox/mysql-support
ixora --url http://127.0.0.1:48000 agents apply examples/toolbox/mysql-support
ixora --url http://127.0.0.1:48000 agents sources mysql-support
ixora --url http://127.0.0.1:48000 agents call mysql-support waiting_tickets
ixora --url http://127.0.0.1:48000 agents call mysql-support ticket_history -p ticket_id=1
ixora --url http://127.0.0.1:48000 agents run mysql-support 'How many tickets are open or pending, by priority?'
```

### sqlite-inventory

This source needs no password. Build the file first with `uv run python dev/ixora-tb/seed/make_sqlite.py`.

```bash
ixora --url http://127.0.0.1:48000 agents diff examples/toolbox/sqlite-inventory
ixora --url http://127.0.0.1:48000 agents apply examples/toolbox/sqlite-inventory
ixora --url http://127.0.0.1:48000 agents sources sqlite-inventory
ixora --url http://127.0.0.1:48000 agents call sqlite-inventory low_stock -p warehouse_code=WH-DEN
ixora --url http://127.0.0.1:48000 agents call sqlite-inventory item_stock -p sku=ITM-007
ixora --url http://127.0.0.1:48000 agents run sqlite-inventory 'Which items are below their reorder point in WH-DEN?'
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
