"""Generate the demo seeds for the ixora-tb stack.

Writes ``postgres/01-shop.sql`` and ``mysql/01-support.sql`` next to this file
from fixed data (a seeded ``random.Random``, fixed dates), so every run gives
the same rows. ``expected_answers()`` computes the sample answers quoted in
``dev/ixora-tb/README.md`` from the same rows.

    uv run python dev/ixora-tb/seed/generate.py          # rewrite the SQL files
    uv run python dev/ixora-tb/seed/generate.py --check  # print expected answers
"""

from __future__ import annotations

import random
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent

FIRST = [
    "Ava",
    "Ben",
    "Chloe",
    "Dan",
    "Ella",
    "Finn",
    "Grace",
    "Hugo",
    "Iris",
    "Jack",
    "Kara",
    "Liam",
    "Maya",
    "Noah",
    "Olive",
    "Paul",
    "Quinn",
    "Rosa",
    "Sam",
    "Tara",
]
LAST = [
    "Adler",
    "Baker",
    "Chen",
    "Diaz",
    "Evans",
    "Fischer",
    "Garcia",
    "Hall",
    "Ito",
    "Jones",
    "Khan",
    "Lopez",
    "Moreau",
    "Nakamura",
    "Olsen",
    "Patel",
]
CITIES = [
    ("Austin", "US"),
    ("Denver", "US"),
    ("Toronto", "CA"),
    ("Chicago", "US"),
    ("Lyon", "FR"),
    ("Berlin", "DE"),
    ("Leeds", "GB"),
    ("Osaka", "JP"),
]


def _people(rng: random.Random, n: int) -> list[str]:
    names: list[str] = []
    while len(names) < n:
        name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
        if name not in names:
            names.append(name)
    return names


def _sql_value(v: object) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, Decimal)):
        return str(v)
    if isinstance(v, datetime):
        return f"'{v:%Y-%m-%d %H:%M:%S}'"
    if isinstance(v, date):
        return f"'{v:%Y-%m-%d}'"
    return "'" + str(v).replace("'", "''") + "'"


def _insert(table: str, cols: list[str], rows: list[tuple]) -> str:
    values = ",\n".join("  (" + ", ".join(_sql_value(v) for v in r) + ")" for r in rows)
    return f"INSERT INTO {table} ({', '.join(cols)}) VALUES\n{values};\n"


# ---------------------------------------------------------------------------
# Postgres "shop"
# ---------------------------------------------------------------------------

PRODUCTS = {
    "Coffee": [
        "House Blend 1kg",
        "Ethiopia Yirgacheffe",
        "Colombia Huila",
        "Decaf Swiss Water",
        "Espresso Roast",
        "Guatemala Antigua",
    ],
    "Tea": [
        "Assam Breakfast",
        "Sencha Green",
        "Earl Grey",
        "Chamomile",
        "Jasmine Pearls",
        "Rooibos Vanilla",
    ],
    "Brewing": [
        "Pour-over Dripper",
        "French Press 1L",
        "Gooseneck Kettle",
        "Burr Grinder",
        "Moka Pot 6-cup",
        "Cold Brew Jar",
    ],
    "Accessories": [
        "Paper Filters x100",
        "Travel Mug",
        "Digital Scale",
        "Milk Frother",
        "Tea Infuser",
        "Cleaning Tablets",
    ],
}


def shop_data() -> dict[str, list[tuple]]:
    rng = random.Random(20261209)
    customers = []
    for i, name in enumerate(_people(rng, 40), start=1):
        city, country = CITIES[(i * 3) % len(CITIES)]
        email = name.lower().replace(" ", ".") + f"{i}@example.com"
        signed_up = date(2025, 1, 1) + timedelta(days=rng.randrange(0, 360))
        customers.append((i, name, email, city, country, signed_up))

    products = []
    pid = 0
    for category, names in PRODUCTS.items():
        for name in names:
            pid += 1
            cents = rng.randrange(450, 12000, 25)
            products.append(
                (pid, f"SKU-{1000 + pid}", name, category, Decimal(cents) / 100)
            )
    price = {p[0]: p[4] for p in products}

    orders, items = [], []
    for oid in range(1, 91):
        cust = rng.randint(1, 40)
        when = date(2026, 1, 1) + timedelta(days=rng.randrange(0, 181))
        status = rng.choices(
            ["delivered", "shipped", "placed", "cancelled"], weights=[55, 20, 15, 10]
        )[0]
        orders.append((oid, cust, when, status, False, None))
        for prod in rng.sample(range(1, pid + 1), rng.choice([1, 2, 2, 3])):
            items.append((oid, prod, rng.randint(1, 4), price[prod]))
    return {
        "customers": customers,
        "products": products,
        "orders": orders,
        "order_items": items,
    }


SHOP_DDL = """\
CREATE TABLE customers (
  id         integer PRIMARY KEY,
  name       text NOT NULL,
  email      text NOT NULL UNIQUE,
  city       text NOT NULL,
  country    text NOT NULL,
  signed_up  date NOT NULL
);
CREATE TABLE products (
  id        integer PRIMARY KEY,
  sku       text NOT NULL UNIQUE,
  name      text NOT NULL,
  category  text NOT NULL,
  price     numeric(10,2) NOT NULL
);
CREATE TABLE orders (
  id           integer PRIMARY KEY,
  customer_id  integer NOT NULL REFERENCES customers (id),
  order_date   date NOT NULL,
  status       text NOT NULL
               CHECK (status IN ('placed', 'shipped', 'delivered', 'cancelled')),
  flagged      boolean NOT NULL DEFAULT false,
  flag_reason  text
);
CREATE TABLE order_items (
  order_id    integer NOT NULL REFERENCES orders (id),
  product_id  integer NOT NULL REFERENCES products (id),
  quantity    integer NOT NULL CHECK (quantity > 0),
  unit_price  numeric(10,2) NOT NULL,
  PRIMARY KEY (order_id, product_id)
);
CREATE INDEX orders_customer_idx ON orders (customer_id);
CREATE INDEX orders_date_idx ON orders (order_date);
"""

SHOP_GRANTS = """\
-- shop_ro reads the tables and nothing else. pg_monitor (granted in
-- 00-roles.sh) lets it read the statistics views the monitor and health
-- toolsets use.
GRANT USAGE ON SCHEMA public TO shop_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO shop_ro;
"""


def shop_sql() -> str:
    d = shop_data()
    cols = {
        "customers": ["id", "name", "email", "city", "country", "signed_up"],
        "products": ["id", "sku", "name", "category", "price"],
        "orders": [
            "id",
            "customer_id",
            "order_date",
            "status",
            "flagged",
            "flag_reason",
        ],
        "order_items": ["order_id", "product_id", "quantity", "unit_price"],
    }
    body = [
        "-- Generated by dev/ixora-tb/seed/generate.py. Do not edit by hand.",
        "-- Runs as the superuser in database shop; objects are owned by shop.",
        "SET ROLE shop;",
        SHOP_DDL,
    ]
    body += [_insert(t, cols[t], d[t]) for t in cols]
    body += [SHOP_GRANTS, "RESET ROLE;"]
    return "\n".join(body)


# ---------------------------------------------------------------------------
# MySQL "support"
# ---------------------------------------------------------------------------

SUBJECTS = [
    "Cannot sign in",
    "Invoice shows wrong amount",
    "Export to CSV fails",
    "Password reset email missing",
    "Upgrade plan",
    "API rate limit reached",
    "Charged twice",
    "Add a new user",
    "Dashboard loads slowly",
    "Cancel subscription",
    "Webhook not firing",
    "Change billing address",
]
COMPANIES = [
    "Northwind",
    "Contoso",
    "Fabrikam",
    "Tailspin",
    "Litware",
    "Adatum",
    "Proseware",
    "Wingtip",
    "Lucerne",
    "Margie Travel",
]
TEAMS = ["billing", "technical", "accounts"]


def support_data() -> dict[str, list[tuple]]:
    rng = random.Random(4242)
    customers = []
    for i, name in enumerate(_people(rng, 40), start=1):
        plan = rng.choices(["free", "pro", "enterprise"], weights=[40, 40, 20])[0]
        customers.append(
            (i, name, COMPANIES[i % len(COMPANIES)], plan, CITIES[i % len(CITIES)][1])
        )

    agents = []
    for i, name in enumerate(_people(rng, 12), start=1):
        agents.append(
            (
                i,
                name,
                TEAMS[i % 3],
                date(2023, 1, 1) + timedelta(days=rng.randrange(0, 900)),
            )
        )

    tickets, events = [], []
    eid = 0

    def event(tid: int, kind: str, actor: str, at: datetime) -> None:
        nonlocal eid
        eid += 1
        events.append((eid, tid, kind, actor, at))

    for tid in range(1, 61):
        cust = rng.randint(1, 40)
        agent = rng.randint(1, 12)
        priority = rng.choices(
            ["low", "normal", "high", "urgent"], weights=[20, 45, 25, 10]
        )[0]
        status = rng.choices(
            ["open", "pending", "solved", "closed"], weights=[25, 15, 30, 30]
        )[0]
        opened = datetime(2026, 9, 1, 8) + timedelta(hours=rng.randrange(0, 24 * 90))
        closed = (
            opened + timedelta(hours=rng.randrange(2, 96))
            if status in ("solved", "closed")
            else None
        )
        tickets.append(
            (tid, cust, agent, rng.choice(SUBJECTS), priority, status, opened, closed)
        )
        event(tid, "opened", "customer", opened)
        event(tid, "assigned", "system", opened + timedelta(minutes=5))
        if priority == "urgent" and status != "open":
            event(tid, "escalated", "agent", opened + timedelta(minutes=45))
        if closed is not None:
            event(tid, "solved", "agent", closed)
    return {
        "customers": customers,
        "agents": agents,
        "tickets": tickets,
        "ticket_events": events,
    }


SUPPORT_DDL = """\
CREATE TABLE customers (
  id       INT PRIMARY KEY,
  name     VARCHAR(80) NOT NULL,
  company  VARCHAR(80) NOT NULL,
  plan     VARCHAR(16) NOT NULL,
  country  CHAR(2) NOT NULL
) ENGINE=InnoDB;
CREATE TABLE agents (
  id         INT PRIMARY KEY,
  name       VARCHAR(80) NOT NULL,
  team       VARCHAR(16) NOT NULL,
  hired_on   DATE NOT NULL
) ENGINE=InnoDB;
CREATE TABLE tickets (
  id           INT PRIMARY KEY,
  customer_id  INT NOT NULL,
  agent_id     INT NOT NULL,
  subject      VARCHAR(120) NOT NULL,
  priority     VARCHAR(8) NOT NULL,
  status       VARCHAR(8) NOT NULL,
  opened_at    DATETIME NOT NULL,
  closed_at    DATETIME NULL,
  KEY tickets_status_idx (status),
  CONSTRAINT tickets_customer_fk FOREIGN KEY (customer_id) REFERENCES customers (id),
  CONSTRAINT tickets_agent_fk FOREIGN KEY (agent_id) REFERENCES agents (id)
) ENGINE=InnoDB;
CREATE TABLE ticket_events (
  id          INT PRIMARY KEY,
  ticket_id   INT NOT NULL,
  event_type  VARCHAR(16) NOT NULL,
  actor       VARCHAR(16) NOT NULL,
  created_at  DATETIME NOT NULL,
  CONSTRAINT events_ticket_fk FOREIGN KEY (ticket_id) REFERENCES tickets (id)
) ENGINE=InnoDB;
"""


def support_sql() -> str:
    d = support_data()
    cols = {
        "customers": ["id", "name", "company", "plan", "country"],
        "agents": ["id", "name", "team", "hired_on"],
        "tickets": [
            "id",
            "customer_id",
            "agent_id",
            "subject",
            "priority",
            "status",
            "opened_at",
            "closed_at",
        ],
        "ticket_events": ["id", "ticket_id", "event_type", "actor", "created_at"],
    }
    body = [
        "-- Generated by dev/ixora-tb/seed/generate.py. Do not edit by hand.",
        "-- Runs in database support (MYSQL_DATABASE).",
        SUPPORT_DDL,
    ]
    body += [_insert(t, cols[t], d[t]) for t in cols]
    return "\n".join(body)


# ---------------------------------------------------------------------------
# Expected answers for the README
# ---------------------------------------------------------------------------


def expected_answers() -> dict[str, str]:
    shop = shop_data()
    status = {o[0]: o[3] for o in shop["orders"]}
    order_cust = {o[0]: o[1] for o in shop["orders"]}
    order_date = {o[0]: o[2] for o in shop["orders"]}
    cust_name = {c[0]: c[1] for c in shop["customers"]}
    category = {p[0]: p[3] for p in shop["products"]}

    revenue: dict[int, Decimal] = defaultdict(Decimal)
    by_cat: dict[str, Decimal] = defaultdict(Decimal)
    for oid, prod, qty, unit in shop["order_items"]:
        if status[oid] == "cancelled":
            continue
        revenue[order_cust[oid]] += qty * unit
        if date(2026, 4, 1) <= order_date[oid] <= date(2026, 6, 30):
            by_cat[category[prod]] += qty * unit
    top = sorted(revenue.items(), key=lambda kv: (-kv[1], kv[0]))[:4]
    assert top[2][1] != top[3][1], "tie at rank 3; change the seed"
    cats = sorted(by_cat.items(), key=lambda kv: -kv[1])
    assert cats[0][1] != cats[1][1]

    sup = support_data()
    agent_name = {a[0]: a[1] for a in sup["agents"]}
    waiting = Counter(t[4] for t in sup["tickets"] if t[5] in ("open", "pending"))
    solved = Counter(t[2] for t in sup["tickets"] if t[5] in ("solved", "closed"))
    best = solved.most_common(2)
    assert best[0][1] != best[1][1], "tie for most solved; change the seed"

    return {
        "pg_top3": "; ".join(f"{cust_name[c]} {v:.2f}" for c, v in top[:3]),
        "pg_q2_category": f"{cats[0][0]} {cats[0][1]:.2f}",
        "my_waiting": ", ".join(
            f"{p} {waiting[p]}" for p in ("urgent", "high", "normal", "low")
        )
        + f" (total {sum(waiting.values())})",
        "my_top_solver": f"{agent_name[best[0][0]]} {best[0][1]}",
    }


def main() -> None:
    if "--check" in sys.argv:
        for k, v in expected_answers().items():
            print(f"{k}: {v}")
        for name, d in (("shop", shop_data()), ("support", support_data())):
            print(name, {t: len(r) for t, r in d.items()})
        return
    (HERE / "postgres" / "01-shop.sql").write_text(shop_sql())
    (HERE / "mysql" / "01-support.sql").write_text(support_sql())


if __name__ == "__main__":
    main()
