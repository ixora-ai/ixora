# ixora-tb demo stack

This stack runs the Ixora API built from this checkout next to two seeded demo databases, so the agents in [`examples/toolbox`](../../examples/toolbox) have something real to query. It is a separate compose project named `ixora-tb`, with its own container names, ports and volumes, so it runs beside any other local Ixora stack. It has no UI, and `IXORA_AUTH=none` means the CLI needs no sign-in.

| Service | Container | Host address | What it holds |
|---|---|---|---|
| `agentos-api` | `ixora-tb-api` | 127.0.0.1:48000 | The Ixora API, with the repository mounted at `/app` |
| `agentos-db` | `ixora-tb-db` | 127.0.0.1:45432 | The API's own Postgres |
| `tb-demo-pg` | `tb-demo-pg` | 127.0.0.1:45433 | Postgres 17, database `shop` |
| `tb-demo-mysql` | `tb-demo-mysql` | 127.0.0.1:43306 | MySQL 8.4, database `support` |
| (file) | | `dev/ixora-tb/data/inventory.db` | SQLite, the inventory database |

Inside the compose network the API reaches the demo databases by service name, as `tb-demo-pg:5432` and `tb-demo-mysql:3306`, and it reads the SQLite file at `/app/dev/ixora-tb/data/inventory.db`.

## Start and stop

Run these from the repository root. The SQLite file must exist before you apply the `sqlite-inventory` agent, and the script rebuilds it from scratch each time.

```bash
cp dev/ixora-tb/tb.env.example dev/ixora-tb/tb.env    # then set a model key, or add one later with `ixora models`
uv run python dev/ixora-tb/seed/make_sqlite.py

docker compose -p ixora-tb -f compose.yaml -f dev/ixora-tb/compose.tb.yaml \
  --env-file dev/ixora-tb/tb.env up -d --build agentos-api tb-demo-pg tb-demo-mysql

docker compose -p ixora-tb -f compose.yaml -f dev/ixora-tb/compose.tb.yaml \
  --env-file dev/ixora-tb/tb.env ps                     # wait until all three are healthy
```

The API starts only after both demo databases report healthy, and each health check passes only once its seed has finished, because the last seed file creates the table `seed.complete` that the check queries.

To stop the stack, run `down` with the same flags. Add `-v` to delete the volumes as well; the next `up` then seeds both databases again from `seed/`.

```bash
docker compose -p ixora-tb -f compose.yaml -f dev/ixora-tb/compose.tb.yaml \
  --env-file dev/ixora-tb/tb.env down        # add -v to reseed on the next up
```

## Logins

Each demo database has a read-only login, and the example agents use it. On these logins the database grants are what stop a write: the read-only session setting that Ixora adds for `access: read_only` can be turned off with a `SET`, so it is only a second guard.

| Database | Login | Password in `tb.env` | Manifest reference | Grants |
|---|---|---|---|---|
| Postgres `shop` | `shop` | `TB_SHOP_PASSWORD` | `${SHOP_PASSWORD}` | Owner of the database and its tables |
| Postgres `shop` | `shop_ro` | `TB_SHOP_RO_PASSWORD` | `${SHOP_RO_PASSWORD}` | `SELECT` on the tables, and `pg_monitor` for the statistics views |
| MySQL `support` | `support_ro` | `TB_SUPPORT_RO_PASSWORD` | `${SUPPORT_RO_PASSWORD}` | `SELECT` on `support`, `PROCESS`, `SELECT` on `performance_schema`, and `SELECT` and `EXECUTE` on `sys` |

The `tb.env` names carry a `TB_` prefix on purpose. `tb.env` is also the API container's environment, and with different names no agent can pick a password up from there by accident; the only way in is `ixora agents apply`, which reads the manifest's reference from your shell.

The admin logins (`postgres` with `TB_PG_ADMIN_PASSWORD`, `root` with `TB_MYSQL_ROOT_PASSWORD`) are only for the containers and their health checks. Postgres preloads `pg_stat_statements`, so the monitor tool `list_query_stats` has data to read.

## Seed data

`seed/generate.py` writes `seed/postgres/01-shop.sql` and `seed/mysql/01-support.sql` from fixed data, and `seed/make_sqlite.py` builds the SQLite file the same way, so every run produces the same rows. After you change a generator, run `uv run python dev/ixora-tb/seed/generate.py` and `uv run pytest dev/ixora-tb/test_demo.py`; the tests fail when the SQL files or the answers below no longer match the generators.

| Database | Tables (rows) |
|---|---|
| `shop` | `customers` (40), `products` (24), `orders` (90), `order_items` (177) |
| `support` | `customers` (40), `agents` (12), `tickets` (60), `ticket_events` (159) |
| `inventory` | `warehouses` (5), `items` (40), `stock_levels` (143), `movements` (200) |

## Expected answers

A verifier can check an agent's answer against these values, which the tests compute from the seed. Revenue is quantity times unit price, and cancelled orders never count.

**postgres-sales**

| Question | Expected answer |
|---|---|
| Who are our top 3 customers by revenue? | Hugo Garcia 1039.50; Tara Khan 938.25; Ava Hall 893.00 |
| Which product category earned the most from April to June 2026, and how much? | Brewing 2833.00 (Accessories is second with 2007.50) |

**mysql-support**

| Question | Expected answer |
|---|---|
| How many tickets are open or pending, by priority? | urgent 2, high 4, normal 10, low 7 (total 23) |
| Which support agent has solved the most tickets? | Grace Olsen 6 (solved or closed; Ben Jones and Iris Moreau follow with 4) |

**sqlite-inventory**

| Question | Expected answer |
|---|---|
| Which items are below their reorder point in WH-DEN? | ITM-020, ITM-011, ITM-001, ITM-036 (Spirit level, Wall socket, Hex bolt M8, Flexible hose 30cm) |
| How many units of ITM-007 do we hold in total? | 174 units in 3 warehouses |

The direct tool calls that return these values are listed in [`examples/toolbox/README.md`](../../examples/toolbox/README.md).
