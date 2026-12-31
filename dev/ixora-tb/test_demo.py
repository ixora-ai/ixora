"""Checks for the ixora-tb demo stack seeds and the cookbook example agents.

    uv run pytest dev/ixora-tb/test_demo.py

No database or network. The Toolbox tests run the local ``toolbox`` binary
against a SQLite file built in a temp directory, and skip when it is absent.
"""

from __future__ import annotations

import importlib.util
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.fixtures.manifests import read_manifest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
# The cookbook and ibmi-examples repositories, cloned by `make examples`.
EXAMPLES_DIR = ROOT / ".examples"
requires_examples = pytest.mark.skipif(
    not (EXAMPLES_DIR / "cookbook").is_dir()
    or not (EXAMPLES_DIR / "ibmi-examples").is_dir(),
    reason="the example repositories are not cloned; run `make examples`",
)


def example(name: str) -> Path:
    """The folder of the example agent named ``name``."""
    found = [
        p.parent
        for suffix in ("md", "yaml")
        for p in EXAMPLES_DIR.glob(f"*/**/agent.{suffix}")
        if p.parent.name == name
    ]
    assert len(found) == 1, f"example {name!r}: found {found}"
    return found[0]


AGENTS = ["postgres-sales", "mysql-support", "sqlite-inventory", "ibmi-employees"]

SOURCE_RE = re.compile(r"^[a-z][a-z0-9_]{0,29}$")
TOOL_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]{0,63}$")
REF_RE = re.compile(r"\$\{([A-Z][A-Z0-9_]*)\}")
TOP_KEYS = {
    "apiVersion",
    "kind",
    "id",
    "name",
    "description",
    "instructions",
    "model",
    "sources",
    "tools",
    "tool_files",
    "prebuilt",
    "toolkits",
    "skills",
    "knowledge",
    "learning",
    "allow_override",
    "company",
    "filesystem",
    "options",
    "metadata",
    "reasoning_model",
    "followup_model",
}
# Tool names of the Toolbox 1.19 prebuilt files (TOOLBOX.md section 3) and the
# IBM i employee_information toolset; a user tool may not reuse them.
PREBUILT_NAMES = {
    "postgres": {
        "execute_sql",
        "list_tables",
        "list_views",
        "list_schemas",
        "list_triggers",
        "list_indexes",
        "list_sequences",
        "list_stored_procedure",
        "list_active_queries",
        "long_running_transactions",
        "list_locks",
        "list_query_stats",
        "get_query_plan",
        "list_database_stats",
        "list_top_bloated_tables",
        "list_invalid_indexes",
        "list_table_stats",
        "get_column_cardinality",
        "list_autovacuum_configurations",
        "list_tablespaces",
        "database_overview",
        "list_pg_settings",
        "list_available_extensions",
        "list_installed_extensions",
        "list_memory_configurations",
        "replication_stats",
        "list_replication_slots",
        "list_publication_tables",
        "list_roles",
    },
    "mysql": {
        "execute_sql",
        "list_tables",
        "get_query_plan",
        "list_active_queries",
        "list_all_locks",
        "list_table_fragmentation",
        "list_table_stats",
        "list_tables_missing_unique_indexes",
        "show_query_stats",
    },
    "sqlite": {"execute_sql", "list_tables"},
    "ibmi": {
        "get_employee_details",
        "find_employees_by_department",
        "find_employees_by_job",
        "search_employees",
    },
}
COLLECTIONS = {
    "postgres": {"data", "monitor", "health", "view-config", "replication", "all"},
    "mysql": {"data", "monitor", "all"},
    "sqlite": {"sqlite_database_tools", "all"},
}


def _load(agent: str) -> tuple[dict, dict]:
    folder = example(agent)
    (path,) = [f for f in (folder / "agent.md", folder / "agent.yaml") if f.is_file()]
    manifest = read_manifest(path)
    tools = dict(manifest.get("tools") or {})
    for rel in manifest.get("tool_files") or []:
        extra = yaml.safe_load((folder / rel).read_text())["tools"]
        assert not set(extra) & set(tools), f"{agent}: tool defined twice"
        tools.update(extra)
    return manifest, tools


def _module(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, HERE / "seed" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# Manifests
# ---------------------------------------------------------------------------


@requires_examples
@pytest.mark.parametrize("agent", AGENTS)
def test_manifest_shape(agent: str) -> None:
    manifest, tools = _load(agent)
    folder = example(agent)
    assert manifest["apiVersion"] == "ixora/v3"
    assert manifest["kind"] == "Agent"
    assert manifest["id"] == agent
    assert set(manifest) <= TOP_KEYS
    assert "model" not in manifest
    instructions = manifest["instructions"]
    if isinstance(instructions, dict):
        instructions = (folder / instructions["file"]).read_text()
    assert instructions.strip()

    sources = manifest["sources"]
    for name, src in sources.items():
        assert SOURCE_RE.match(name), name
        assert src.get("access", "read_only") in ("read_only", "read_write")
        for key, value in src.items():
            if isinstance(value, str) and "${" in value:
                assert key == "password", (
                    f"{agent}.{name}.{key}: only password is a reference"
                )
                assert REF_RE.fullmatch(value), value

    reads = [t for t in tools.values() if not t.get("confirm")]
    assert 3 <= len([t for t in reads if t.get("parameters")]) <= 5
    # Up to five tools for questions, plus the parameterless whoami that
    # shows which login a run with --connection uses.
    assert len(reads) <= 6
    for name, tool in tools.items():
        assert TOOL_RE.match(name), name
        assert tool["description"]
        src = sources[tool["source"]]
        family = tool["type"].removesuffix("-sql")
        assert family == src["type"], f"{name}: {tool['type']} on {src['type']}"
        assert "${" not in yaml.safe_dump(tool), f"{name}: no references in tools"


@requires_examples
@pytest.mark.parametrize("agent", AGENTS)
def test_placeholders_match_parameters(agent: str) -> None:
    _, tools = _load(agent)
    for name, tool in tools.items():
        stmt, params = (
            tool["statement"],
            [p["name"] for p in tool.get("parameters", [])],
        )
        if tool["type"] == "postgres-sql":
            used = sorted({int(n) for n in re.findall(r"\$(\d+)", stmt)})
            assert used == list(range(1, len(params) + 1)), name
        elif tool["type"] in ("mysql-sql", "sqlite-sql"):
            # Each ? binds the next parameter, so the count must match exactly.
            assert stmt.count("?") == len(params), name
        else:
            assert set(re.findall(r":([a-z_]+)\b", stmt)) == set(params), name
        for p in tool.get("parameters", []):
            assert p["type"] in ("string", "integer", "float", "boolean"), name


@requires_examples
@pytest.mark.parametrize("agent", AGENTS)
def test_prebuilt_entries(agent: str) -> None:
    manifest, tools = _load(agent)
    sources = manifest["sources"]
    for entry in manifest["prebuilt"]:
        entry = {"source": entry} if isinstance(entry, str) else entry
        stype = sources[entry["source"]]["type"]
        assert not set(tools) & PREBUILT_NAMES[stype], (
            "user tool reuses a prebuilt name"
        )
        if stype != "ibmi":
            assert set(entry.get("toolsets", [])) <= COLLECTIONS[stype]
            named = set(entry.get("exclude", [])) | set(entry.get("confirm", []))
            assert named <= PREBUILT_NAMES[stype]


@requires_examples
def test_postgres_sales_write_path() -> None:
    manifest, tools = _load("postgres-sales")
    assert manifest["sources"]["shop"].get("access", "read_only") == "read_only"
    # The write access comes from the connection shop_rw (read_write); the
    # source sets none, so it can be remapped to a read-only connection.
    assert manifest["sources"]["shop_rw"] == {
        "type": "postgres",
        "connection": "shop_rw",
    }
    writes = [n for n, t in tools.items() if t["source"] == "shop_rw"]
    assert writes == ["flag_order"]
    assert tools["flag_order"]["confirm"] is True
    assert manifest["prebuilt"] == [
        {"source": "shop", "toolsets": ["data", "monitor", "health"]}
    ]


def test_no_real_names_or_secrets() -> None:
    text = (
        "\n".join(p.read_text() for p in EXAMPLES_DIR.rglob("*.y*ml") if p.is_file())
        + (HERE / "tb.env.example").read_text()
    )
    for banned in ("adam", "ashedivy", "common1", "rzkh", "oss75dev"):
        assert banned not in text.lower()


# ---------------------------------------------------------------------------
# Seeds
# ---------------------------------------------------------------------------


def test_generated_sql_is_current() -> None:
    gen = _module("generate")
    assert (HERE / "seed/postgres/01-shop.sql").read_text() == gen.shop_sql()
    assert (HERE / "seed/mysql/01-support.sql").read_text() == gen.support_sql()


def test_seed_sizes() -> None:
    gen = _module("generate")
    for data in (gen.shop_data(), gen.support_data()):
        for table, rows in data.items():
            assert 12 <= len(rows) <= 200, table


@requires_examples
def test_readme_answers_match_seed(tmp_path: Path) -> None:
    readme = (HERE / "README.md").read_text()
    for answer in _module("generate").expected_answers().values():
        for part in re.split(r"; |, | \(", answer):
            assert part.rstrip(")") in readme, part

    db = tmp_path / "inventory.db"
    _module("make_sqlite").build(db)
    _, tools = _load("sqlite-inventory")
    con = sqlite3.connect(db)
    low = con.execute(tools["low_stock"]["statement"], ["WH-DEN"]).fetchall()
    stock = con.execute(tools["item_stock"]["statement"], ["ITM-007"]).fetchall()
    con.close()
    assert ", ".join(r[0] for r in low) in readme
    assert f"{sum(r[4] for r in stock)} units in {len(stock)} warehouses" in readme


def test_sqlite_build_is_deterministic(tmp_path: Path) -> None:
    mod = _module("make_sqlite")
    dumps = []
    for name in ("a.db", "b.db"):
        mod.build(tmp_path / name)
        con = sqlite3.connect(tmp_path / name)
        dumps.append("\n".join(con.iterdump()))
        assert con.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
        con.close()
    assert dumps[0] == dumps[1]


# ---------------------------------------------------------------------------
# Toolbox binary (local; skipped without it)
# ---------------------------------------------------------------------------

needs_toolbox = pytest.mark.skipif(not shutil.which("toolbox"), reason="no toolbox")


# The documents of the connections seed/connections.sh adds, which the
# examples' named sources (``connection: <name>``) run on.
CONNECTIONS: dict[str, dict[str, object]] = {
    "shop_ro": {"host": "tb-demo-pg", "port": 5432, "database": "shop",
                "user": "shop_ro", "password": "${PASSWORD}"},
    "shop_rw": {"host": "tb-demo-pg", "port": 5432, "database": "shop",
                "user": "shop", "password": "${PASSWORD}"},
    "inventory": {"database": "/app/dev/ixora-tb/data/inventory.db"},
}  # fmt: skip


def _render(agent: str, overrides: dict[str, dict]) -> str:
    """Flat Toolbox config for the agent's own tools, Ixora keys dropped; a
    named source gets its demo connection's document."""
    manifest, tools = _load(agent)
    docs = []
    for name, src in manifest["sources"].items():
        doc = {"kind": "source", "name": name}
        if "connection" in src:
            src = {"type": src["type"], **CONNECTIONS[src["connection"]]}
        doc.update({k: v for k, v in src.items() if k != "access"})
        doc.update(overrides.get(name, {}))
        docs.append(doc)
    for name, tool in tools.items():
        doc = {"kind": "tool", "name": name}
        doc.update({k: v for k, v in tool.items() if k != "confirm"})
        docs.append(doc)
    text = yaml.safe_dump_all(docs, sort_keys=False)
    # Single-quoted references, as the renderer writes them (PLAN section 5).
    return REF_RE.sub(lambda m: f"'${{{m.group(1)}}}'", text)


def _invoke(config: Path, tool: str, params: str, env: dict | None = None):
    return subprocess.run(
        [
            "toolbox",
            "invoke",
            tool,
            params,
            "--config",
            str(config),
            "--log-level",
            "ERROR",
        ],
        capture_output=True,
        text=True,
        timeout=60,
        env={"PATH": "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin", **(env or {})},
    )


@requires_examples
@needs_toolbox
@pytest.mark.parametrize(
    ("tool", "params", "expect"),
    [
        ("low_stock", '{"warehouse_code": "WH-DEN"}', "ITM-020"),
        ("item_stock", '{"sku": "ITM-007"}', "WH-"),
        ("recent_movements", '{"sku": "ITM-007", "limit": 3}', "moved_at"),
        ("warehouse_summary", "{}", "WH-LYN"),
    ],
)
def test_sqlite_tools_run_in_toolbox(tmp_path, tool, params, expect) -> None:
    db = tmp_path / "inventory.db"
    _module("make_sqlite").build(db)
    cfg = tmp_path / "tools.yaml"
    cfg.write_text(
        _render("sqlite-inventory", {"inventory": {"database": f"file:{db}?mode=ro"}})
    )
    out = _invoke(cfg, tool, params)
    assert out.returncode == 0, out.stderr
    assert expect in out.stdout


@requires_examples
@needs_toolbox
@pytest.mark.parametrize("agent", ["postgres-sales", "mysql-support"])
def test_config_parses_in_toolbox(tmp_path, agent) -> None:
    """The invoke trick: a parsed config fails only on the closed port."""
    manifest, _ = _load(agent)
    over = {name: {"host": "127.0.0.1", "port": 1} for name in manifest["sources"]}
    cfg = tmp_path / "tools.yaml"
    cfg.write_text(_render(agent, over))
    env = {m: "demo-pass" for m in REF_RE.findall(cfg.read_text())}
    out = _invoke(cfg, "__x__", "{}", env)
    assert out.returncode == 1
    assert "connection refused" in out.stderr.lower(), out.stderr
