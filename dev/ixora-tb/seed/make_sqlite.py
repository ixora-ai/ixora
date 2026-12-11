"""Build the demo SQLite database dev/ixora-tb/data/inventory.db.

The file is rebuilt from scratch on every run from fixed data (a seeded
``random.Random``), so it always holds the same rows. The API container sees
the repository at /app, so a manifest names it
/app/dev/ixora-tb/data/inventory.db.

    uv run python dev/ixora-tb/seed/make_sqlite.py [path]
"""

from __future__ import annotations

import os
import random
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "inventory.db"

WAREHOUSES = [
    (1, "WH-AUS", "Austin Central", "Austin"),
    (2, "WH-DEN", "Denver North", "Denver"),
    (3, "WH-CHI", "Chicago Lakeside", "Chicago"),
    (4, "WH-TOR", "Toronto East", "Toronto"),
    (5, "WH-LYN", "Lyon Sud", "Lyon"),
]
ITEMS = {
    "Fasteners": [
        "Hex bolt M8",
        "Hex nut M8",
        "Wood screw 40mm",
        "Wall anchor 6mm",
        "Washer M10",
        "Rivet 4mm",
        "Cable tie 200mm",
        "Hinge 75mm",
    ],
    "Electrical": [
        "LED bulb E27",
        "Extension cord 5m",
        "Wall socket",
        "Light switch",
        "Cable 2.5mm 50m",
        "Junction box",
        "Circuit breaker 16A",
        "Motion sensor",
    ],
    "Tools": [
        "Claw hammer",
        "Screwdriver set",
        "Tape measure 8m",
        "Spirit level",
        "Utility knife",
        "Socket wrench set",
        "Cordless drill",
        "Pliers",
    ],
    "Paint": [
        "White emulsion 5L",
        "Primer 2.5L",
        "Wood stain 1L",
        "Masking tape",
        "Roller kit",
        "Brush set",
        "Paint tray",
        "Drop cloth",
    ],
    "Plumbing": [
        "PTFE tape",
        "Pipe wrench",
        "Basin tap",
        "Flexible hose 30cm",
        "Shower head",
        "Sink trap",
        "Ball valve 15mm",
        "Pipe clip 22mm",
    ],
}

SCHEMA = """
CREATE TABLE warehouses (
  id    INTEGER PRIMARY KEY,
  code  TEXT NOT NULL UNIQUE,
  name  TEXT NOT NULL,
  city  TEXT NOT NULL
);
CREATE TABLE items (
  id             INTEGER PRIMARY KEY,
  sku            TEXT NOT NULL UNIQUE,
  name           TEXT NOT NULL,
  category       TEXT NOT NULL,
  unit_cost      REAL NOT NULL,
  reorder_point  INTEGER NOT NULL
);
CREATE TABLE stock_levels (
  warehouse_id  INTEGER NOT NULL REFERENCES warehouses (id),
  item_id       INTEGER NOT NULL REFERENCES items (id),
  on_hand       INTEGER NOT NULL,
  PRIMARY KEY (warehouse_id, item_id)
);
CREATE TABLE movements (
  id            INTEGER PRIMARY KEY,
  item_id       INTEGER NOT NULL REFERENCES items (id),
  warehouse_id  INTEGER NOT NULL REFERENCES warehouses (id),
  kind          TEXT NOT NULL
                CHECK (kind IN ('receipt', 'shipment', 'adjustment', 'transfer')),
  quantity      INTEGER NOT NULL,
  moved_at      TEXT NOT NULL
);
"""


def build(path: Path) -> None:
    rng = random.Random(777)
    items = []
    iid = 0
    for category, names in ITEMS.items():
        for name in names:
            iid += 1
            items.append(
                (
                    iid,
                    f"ITM-{iid:03d}",
                    name,
                    category,
                    rng.randrange(25, 9000) / 100,
                    rng.choice([10, 20, 25, 40]),
                )
            )

    stock = []
    for wh in WAREHOUSES:
        for item in items:
            if rng.random() < 0.75:
                stock.append((wh[0], item[0], rng.randrange(0, 121)))

    movements = []
    for mid in range(1, 201):
        wh_id, item_id, _ = rng.choice(stock)
        kind = rng.choices(
            ["receipt", "shipment", "adjustment", "transfer"], weights=[35, 45, 10, 10]
        )[0]
        qty = rng.randrange(1, 60)
        if kind in ("shipment", "transfer") or (
            kind == "adjustment" and rng.random() < 0.5
        ):
            qty = -qty
        at = datetime(2026, 10, 1, 7) + timedelta(
            minutes=rng.randrange(0, 60 * 24 * 60)
        )
        movements.append(
            (mid, item_id, wh_id, kind, qty, at.strftime("%Y-%m-%d %H:%M:%S"))
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-journal", "-wal", "-shm"):
        Path(f"{path}{suffix}").unlink(missing_ok=True)
    con = sqlite3.connect(path)
    try:
        con.executescript(SCHEMA)
        con.executemany("INSERT INTO warehouses VALUES (?, ?, ?, ?)", WAREHOUSES)
        con.executemany("INSERT INTO items VALUES (?, ?, ?, ?, ?, ?)", items)
        con.executemany("INSERT INTO stock_levels VALUES (?, ?, ?)", stock)
        con.executemany("INSERT INTO movements VALUES (?, ?, ?, ?, ?, ?)", movements)
        con.commit()
    finally:
        con.close()
    # The API container runs as uid 61000, so the file must be world-readable.
    os.chmod(path, 0o644)


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_PATH
    build(target)
    print(target)
