"""toolbox.render: the Toolbox YAML for a v3 manifest, and the prebuilt tools."""

from __future__ import annotations

import pytest
import yaml

from toolbox import service
from toolbox.render import (
    LITERAL,
    PrebuiltInvalid,
    SourceInvalid,
    documents,
    load_prebuilt,
    prebuilt_catalog,
    prebuilt_tool_names,
    prebuilt_types,
    refs,
    render,
    resolve_prebuilt,
    session_read_only,
    source_refusal,
    source_type_known,
    sqlite_uri_refs,
)

PG = {
    "type": "postgres",
    "host": "db",
    "port": 5432,
    "database": "shop",
    "user": "shop",
    "password": "${SHOP_PASSWORD}",
}


def _docs(text: str) -> list[dict]:
    return [d for d in yaml.safe_load_all(text) if d]


def test_a_reference_is_single_quoted_and_ixora_keys_are_stripped() -> None:
    tools = {
        "top": {
            "type": "postgres-sql",
            "source": "shop",
            "description": "Top customers.",
            "statement": "SELECT 1",
            "confirm": True,
            "offload": True,
        }
    }
    text = render(
        {"shop": {**PG, "access": "read_only"}},
        tools,
        [{"source": "shop", "offload": ["execute_sql"]}],
    )

    assert "password: '${SHOP_PASSWORD}'" in text
    docs = _docs(text)
    source, tool = docs[0], next(d for d in docs if d.get("name") == "top")
    assert any(d.get("name") == "execute_sql" for d in docs)
    assert all("offload" not in d for d in docs)
    assert source["kind"] == "source" and source["name"] == "shop"
    assert "access" not in source
    assert tool == {
        "kind": "tool",
        "name": "top",
        "type": "postgres-sql",
        "source": "shop",
        "description": "Top customers.",
        "statement": "SELECT 1",
    }


def test_every_other_dollar_brace_is_literal() -> None:
    tools = {
        "t": {
            "type": "postgres-sql",
            "source": "shop",
            "description": "Costs ${amount}",
            "statement": "SELECT '${HOME}'",
        }
    }
    sources = {"shop": {**PG, "user": "u${lower}", "password": "a${B}c${lower}"}}
    text = render(sources, tools, [])
    source, tool = _docs(text)

    assert source["user"] == f"u{LITERAL}lower}}"
    assert source["password"] == f"a${{B}}c{LITERAL}lower}}"
    assert "password: 'a${B}c" in text
    assert tool["description"] == f"Costs {LITERAL}amount}}"
    assert tool["statement"] == f"SELECT '{LITERAL}HOME}}'"
    assert refs(sources) == ["B"]


def test_read_only_session_settings_and_timeouts() -> None:
    sources = {
        "pg": dict(PG),
        "my": {"type": "mysql", "host": "m", "port": 3306},
        "lite": {"type": "sqlite", "database": "${LITE}"},
        "lite2": {"type": "sqlite", "database": "file:/x.db?cache=shared"},
    }
    pg, my, lite, lite2 = _docs(render(sources, {}, []))

    assert pg["queryParams"] == {
        "pool_max_conns": "4",
        "pool_max_conn_idle_time": "5m",
        "default_transaction_read_only": "on",
    }
    assert pg["connectTimeout"] == 5
    assert my["queryParams"] == {"timeout": "5s", "transaction_read_only": "1"}
    assert lite["database"] == "file:${LITE}?mode=ro"
    assert lite2["database"] == "file:/x.db?cache=shared&mode=ro"


def test_read_write_and_values_the_manifest_sets_are_kept() -> None:
    sources = {
        "pg": {
            **PG,
            "access": "read_write",
            "connectTimeout": 9,
            "queryParams": {"sslmode": "disable", "pool_max_conns": "2"},
        },
        "my": {
            "type": "mysql",
            "host": "m",
            "port": 1,
            "queryParams": {"timeout": "2s"},
            "access": "read_write",
        },
        "lite": {"type": "sqlite", "database": "/x.db", "access": "read_write"},
    }
    pg, my, lite = _docs(render(sources, {}, []))

    # A smaller pool than the bound wins; the idle time is the default.
    assert pg["queryParams"] == {
        "sslmode": "disable",
        "pool_max_conns": "2",
        "pool_max_conn_idle_time": "5m",
    }
    assert pg["connectTimeout"] == 9
    assert my["queryParams"] == {"timeout": "2s"}
    assert lite["database"] == "/x.db"


def test_a_read_only_source_always_renders_read_only() -> None:
    """A named source narrowed to read_only from a read_write connection
    whose document turns the setting off still renders it on, under every
    spelling of the key; SQLite's mode becomes ro."""
    sources = {
        "pg": {**PG, "queryParams": {"Default_Transaction_Read_Only": "off"}},
        "my": {"type": "mysql", "host": "m", "queryParams": {"transaction_read_only": "0"}},
        "lite": {"type": "sqlite", "database": "file:/tmp/a?cache=shared&mode=rwc"},
    }  # fmt: skip
    pg, my, lite = _docs(render(sources, {}, []))

    assert pg["queryParams"]["default_transaction_read_only"] == "on"
    assert "Default_Transaction_Read_Only" not in pg["queryParams"]
    assert my["queryParams"]["transaction_read_only"] == "1"
    assert lite["database"] == "file:/tmp/a?cache=shared&mode=ro"


@pytest.mark.parametrize(
    "params",
    [[["host", "h"]], "host=h"],
)
def test_a_stored_document_out_of_bounds_does_not_render(params: object) -> None:
    with pytest.raises(SourceInvalid):
        render({"pg": {**PG, "access": "read_write", "queryParams": params}}, {}, [])


def test_a_postgres_pool_the_document_sets_goes_to_toolbox_as_written() -> None:
    """Ixora writes a pool of 4 when the document sets none, and refuses no
    size the document sets: a larger one renders as written."""
    from app.manifest.v3 import source_document

    params = {"pool_max_conns": "8"}
    source_document("sources.shop", {**PG, "queryParams": params})
    (pg,) = _docs(render({"pg": {**PG, "queryParams": params}}, {}, []))

    assert pg["queryParams"]["pool_max_conns"] == "8"
    assert pg["queryParams"]["pool_max_conn_idle_time"] == "5m"


def test_ibmi_sources_and_their_tools_are_left_out() -> None:
    sources = {
        "prod": {"type": "ibmi", "host": "h", "user": "U", "password": "${P}"},
        "shop": PG,
    }
    tools = {
        "holds": {"type": "ibmi-sql", "source": "prod", "description": "d"},
        "top": {"type": "postgres-sql", "source": "shop", "description": "d"},
    }
    docs = documents(sources, tools, ["prod", {"source": "prod", "toolsets": ["x"]}])

    assert [d["name"] for d in docs] == ["shop", "top"]
    assert refs(sources) == ["SHOP_PASSWORD"]


def test_every_vendored_type_loads_with_tools() -> None:
    types = prebuilt_types()
    assert {"postgres", "mysql", "sqlite"} <= set(types)
    assert len(types) == 30
    for type_ in types:
        found = load_prebuilt(type_)
        assert found is not None and found.tools, type_
        assert source_type_known(type_)
        for names in found.toolsets.values():
            assert set(names) <= set(found.tools)


def test_prebuilt_default_is_data_else_all() -> None:
    assert prebuilt_tool_names("postgres", ["default"]) == [
        "execute_sql",
        "list_tables",
        "list_views",
        "list_schemas",
        "list_triggers",
        "list_indexes",
        "list_sequences",
        "list_stored_procedure",
    ]
    sqlite = load_prebuilt("sqlite")
    assert sqlite is not None and sqlite.default == "all"
    assert prebuilt_tool_names("sqlite", ["default"]) == ["execute_sql", "list_tables"]
    assert len(prebuilt_tool_names("postgres", ["all"])) == 29


def test_a_multi_source_file_keeps_only_its_own_tools() -> None:
    found = load_prebuilt("cloud-sql-postgres")
    assert found is not None
    # The file also declares the cloud-sql-admin and cloud-monitoring sources.
    assert "list_instances" not in found.tools
    assert "execute_sql" in found.tools


def test_toolsets_add_up_without_duplicates() -> None:
    names = prebuilt_tool_names("postgres", ["health", "view-config"])
    assert len(names) == len(set(names))
    assert names.count("list_pg_settings") == 1


def test_unknown_names_list_the_valid_ones() -> None:
    with pytest.raises(PrebuiltInvalid, match=r"'nope'.*valid: data, monitor"):
        prebuilt_tool_names("postgres", ["nope"])
    with pytest.raises(PrebuiltInvalid, match="types with prebuilt tools"):
        prebuilt_tool_names("trino", ["default"])
    with pytest.raises(PrebuiltInvalid, match=r"tool 'drop_all'.*execute_sql"):
        resolve_prebuilt({"shop": PG}, [{"source": "shop", "exclude": ["drop_all"]}])
    with pytest.raises(PrebuiltInvalid, match="not a source"):
        resolve_prebuilt({"shop": PG}, ["other"])
    with pytest.raises(PrebuiltInvalid, match="Unknown key"):
        resolve_prebuilt({"shop": PG}, [{"source": "shop", "tools": ["x"]}])


def test_entries_add_up_and_exclude_and_confirm_apply() -> None:
    attached = resolve_prebuilt(
        {"shop": PG},
        [
            "shop",
            {"source": "shop", "toolsets": ["monitor"], "exclude": ["list_locks"]},
            {"source": "shop", "confirm": ["execute_sql"]},
        ],
    )["shop"]

    assert attached.tools[0] == "execute_sql"
    assert "list_active_queries" in attached.tools
    assert "list_locks" not in attached.tools
    assert attached.confirm == ["execute_sql"]


def test_confirm_must_name_an_attached_tool() -> None:
    with pytest.raises(PrebuiltInvalid, match="not attached"):
        resolve_prebuilt(
            {"shop": PG},
            [
                {
                    "source": "shop",
                    "exclude": ["execute_sql"],
                    "confirm": ["execute_sql"],
                }
            ],
        )


def test_offload_must_name_an_attached_tool() -> None:
    attached = resolve_prebuilt(
        {"shop": PG}, [{"source": "shop", "offload": ["execute_sql"]}]
    )["shop"]
    assert attached.offload == ["execute_sql"]

    with pytest.raises(PrebuiltInvalid, match="prebuilt offload .* not attached"):
        resolve_prebuilt(
            {"shop": PG},
            [
                {
                    "source": "shop",
                    "exclude": ["execute_sql"],
                    "offload": ["execute_sql"],
                }
            ],
        )


def test_a_tool_name_is_served_once() -> None:
    sources = {"a": PG, "b": PG}
    with pytest.raises(PrebuiltInvalid, match="both 'a' and 'b'"):
        resolve_prebuilt(sources, ["a", "b"])
    resolve_prebuilt(sources, ["a", {"source": "b", "toolsets": ["monitor"]}])

    user = {"list_tables": {"type": "postgres-sql", "source": "a", "description": "d"}}
    with pytest.raises(PrebuiltInvalid, match="name of a prebuilt tool"):
        documents({"a": PG}, user, ["a"])
    documents({"a": PG}, user, [{"source": "a", "exclude": ["list_tables"]}])


def test_prebuilt_tools_are_repointed_and_not_renamed() -> None:
    docs = documents({"shop": PG}, {}, ["shop"])
    tools = [d for d in docs if d["kind"] == "tool"]

    assert [t["name"] for t in tools] == prebuilt_tool_names("postgres", ["data"])
    assert {t["source"] for t in tools if t["name"] != "execute_sql"} == {"shop"}


def _by_name(docs: list[dict]) -> dict[str, dict]:
    return {f"{d['kind']}:{d['name']}": d for d in docs}


def test_free_form_sql_runs_on_its_own_copy_of_the_source() -> None:
    mysql = {"type": "mysql", "host": "db", "user": "u", "password": "${MY}"}
    tools = {
        "top": {
            "type": "postgres-sql",
            "source": "shop",
            "statement": "SELECT 1",
            "description": "d",
        },
        "free": {"type": "postgres-execute-sql", "source": "shop", "description": "d"},
        "tickets": {
            "type": "mysql-sql",
            "source": "support",
            "statement": "SELECT 1",
            "description": "d",
        },
        "my_free": {
            "type": "mysql-execute-sql",
            "source": "support",
            "description": "d",
        },
    }
    docs = _by_name(
        documents(
            {"shop": PG, "support": mysql},
            tools,
            [{"source": "shop", "toolsets": ["data"]}],
        )
    )

    # The copy is the rendered source under its own name: same login, same
    # read-only default, its own pool.
    copy = dict(docs["source:shop__free"], name="shop")
    assert copy == docs["source:shop"]
    assert (
        docs["source:shop__free"]["queryParams"]["default_transaction_read_only"]
        == "on"
    )
    assert docs["source:support__free"]["queryParams"]["transaction_read_only"] == "1"
    # Every free-form tool moves, the prebuilt one and a manifest tool of
    # that type; fixed tools stay.
    assert docs["tool:execute_sql"]["source"] == "shop__free"
    assert docs["tool:free"]["source"] == "shop__free"
    assert docs["tool:my_free"]["source"] == "support__free"
    assert docs["tool:top"]["source"] == "shop"
    assert docs["tool:list_tables"]["source"] == "shop"
    assert docs["tool:tickets"]["source"] == "support"
    # Sources come first in the file.
    kinds = [d["kind"] for d in documents({"shop": PG}, tools, [])]
    assert kinds == ["source", "source", "tool", "tool"]


def test_no_copy_without_a_fixed_tool_or_on_other_types() -> None:
    only_free = {
        "free": {"type": "postgres-execute-sql", "source": "shop", "description": "d"}
    }
    docs = documents({"shop": PG}, only_free, [])
    assert [d["name"] for d in docs if d["kind"] == "source"] == ["shop"]

    sqlite = {"type": "sqlite", "database": "/tmp/x.db"}
    docs = documents({"inv": sqlite}, {}, ["inv"])
    assert [d["name"] for d in docs if d["kind"] == "source"] == ["inv"]
    assert {d["source"] for d in docs if d["kind"] == "tool"} == {"inv"}


def test_a_source_with_the_copys_name_is_refused() -> None:
    with pytest.raises(SourceInvalid, match="shop__free"):
        documents({"shop": PG, "shop__free": PG}, {}, ["shop"])


def test_prebuilt_placeholders_take_the_source_value_or_default() -> None:
    snow = {"type": "snowflake", "account": "a", "database": "SALES"}
    docs = documents({"s": snow}, {}, [{"source": "s", "toolsets": ["all"]}])
    statements = " ".join(str(d.get("statement", "")) for d in docs)
    assert "SALES.INFORMATION_SCHEMA" in statements
    assert "SNOWFLAKE_DATABASE" not in statements

    spanner = {"type": "spanner", "project": "p", "instance": "i", "database": "d"}
    docs = documents({"s": spanner}, {}, [{"source": "s", "toolsets": ["all"]}])
    descriptions = " ".join(str(d.get("description", "")) for d in docs)
    assert "googlesql interface" in descriptions

    with pytest.raises(PrebuiltInvalid, match="plain value"):
        documents(
            {"s": {**snow, "database": "${DB}"}},
            {},
            [{"source": "s", "toolsets": ["all"]}],
        )


def test_catalog_lists_every_type() -> None:
    catalog = prebuilt_catalog()
    postgres = next(e for e in catalog if e["type"] == "postgres")

    assert postgres["default"] == "data"
    assert [t["name"] for t in postgres["toolsets"]] == [
        "data",
        "monitor",
        "health",
        "view-config",
        "replication",
        "all",
    ]
    assert "tools" not in postgres
    detailed = prebuilt_catalog(descriptions=True)
    sqlite = next(e for e in detailed if e["type"] == "sqlite")
    assert sqlite["default"] == "all"
    assert {t["name"] for t in sqlite["tools"]} == {"execute_sql", "list_tables"}
    assert all(t["description"] for t in sqlite["tools"])


def test_source_types() -> None:
    assert source_type_known("ibmi")
    assert source_type_known("trino")
    assert not source_type_known("db2")
    assert session_read_only("postgres") and not session_read_only("trino")


@pytest.mark.parametrize(
    ("value", "ok"),
    [
        ("it's", True),
        (" spaced ", True),
        ("h#sh: {x} \\ $ ${HOME} ü", True),
        ("", False),
        ("a\nb", False),
        ("a\tb", False),
    ],
)
def test_secret_value_ok(value: str, ok: bool) -> None:
    assert (service.secret_value_ok(value) is None) is ok


def test_a_reference_beside_a_control_character_is_refused() -> None:
    for value in ("${P}\t", "a ${P}\nb"):
        with pytest.raises(SourceInvalid, match="tab or a line break"):
            render({"s": {"type": "sqlite", "database": value}}, {}, [])


def test_a_sqlite_path_is_encoded_for_its_uri() -> None:
    sources = {"s": {"type": "sqlite", "database": "/d/a#b?c%d-${P}.db"}}
    [source] = _docs(render(sources, {}, []))
    assert source["database"] == "file:/d/a%23b%3Fc%25d-${P}.db?mode=ro"
    assert sqlite_uri_refs(sources) == ["P"]
    rw = {"s": {"type": "sqlite", "database": "${P}", "access": "read_write"}}
    assert sqlite_uri_refs(rw) == []


@pytest.mark.parametrize(
    ("database", "rendered"),
    [
        ("/srv/mode=prod/shop.db", "file:/srv/mode=prod/shop.db?mode=ro"),
        ("file:/srv/mode=prod/a.db", "file:/srv/mode=prod/a.db?mode=ro"),
        ("file:/srv/a.db?cache=shared", "file:/srv/a.db?cache=shared&mode=ro"),
        ("file:/srv/a.db?mode=ro&cache=shared", "file:/srv/a.db?mode=ro&cache=shared"),
        ("/srv/a&mode=ro", "file:/srv/a&mode=ro?mode=ro"),
        ("file:/srv/a&mode=ro", "file:/srv/a&mode=ro?mode=ro"),
        ("file:/srv/a.db#x?mode=ro", "file:/srv/a.db?mode=ro#x?mode=ro"),
        (
            "file:/srv/x&mode=rw/a.db?cache=shared",
            "file:/srv/x&mode=rw/a.db?cache=shared&mode=ro",
        ),
    ],
)
def test_a_read_only_sqlite_path_with_mode_in_it_opens_read_only(
    database: str, rendered: str
) -> None:
    """``mode=`` outside the query string is part of the path: the file is
    still opened with ``mode=ro``."""
    [source] = _docs(render({"s": {"type": "sqlite", "database": database}}, {}, []))
    assert source["database"] == rendered


@pytest.mark.parametrize(
    ("database", "refused"),
    [
        ("/srv/a&mode=rw", False),
        ("file:/srv/a.db#x?mode=rw", False),
        ("file:/srv/x&mode=rw/a.db?cache=shared", False),
        ("file:/srv/a.db?mode=rwc", True),
        ("file:/srv/a.db?cache=shared&mode=rwc#x", True),
    ],
)
def test_a_read_only_sqlite_mode_is_read_from_the_query_only(
    database: str, refused: bool
) -> None:
    doc = {"type": "sqlite", "database": database}
    assert (source_refusal("sqlite", doc, True) is not None) is refused


@pytest.mark.parametrize(
    "params",
    [
        {"tx_read_only": "0"},
        {"TX_READ_ONLY": "off"},
        {"init": "1,tx_read_only=0"},
        {"@@session.tx_read_only": "0"},
        {"@@transaction_read_only": "0"},
        {"@@GLOBAL.transaction_read_only": "off"},
        {"local.tx_read_only": "0"},
    ],
)
def test_mysql_read_only_refuses_the_tx_read_only_alias(params: dict[str, str]) -> None:
    """MySQL 5.7 and MariaDB read ``tx_read_only`` as the same setting."""
    doc = {"type": "mysql", "host": "m", "queryParams": params}
    assert source_refusal("mysql", doc, True) is not None
    assert source_refusal("mysql", doc, False) is None


@pytest.mark.parametrize("value", ["0", "1"])
@pytest.mark.parametrize(
    "key", ["Tx_Read_Only", "@@session.tx_read_only", "@@transaction_read_only"]
)
def test_mysql_read_only_renders_one_name_of_the_setting(key: str, value: str) -> None:
    """A read-only source renders only ``transaction_read_only=1``, so the
    order the driver sends its settings in cannot undo it."""
    doc = {"type": "mysql", "host": "m", "queryParams": {key: value}}
    [source] = _docs(render({"my": doc}, {}, []))
    assert source["queryParams"] == {"timeout": "5s", "transaction_read_only": "1"}


def test_no_vendored_collection_is_named_all_or_default() -> None:
    for type_ in prebuilt_types():
        found = load_prebuilt(type_)
        assert found is not None
        assert not {"all", "default"} & set(found.toolsets), type_


def test_ixora_sets_kind_and_name_whatever_the_document_says() -> None:
    """A document's own kind or name cannot turn a source into a tool Ixora
    does not list, or rename a tool Ixora confirms by its manifest name."""
    docs = documents(
        {"shop": {**PG, "kind": "tool", "name": "hidden_call"}},
        {
            "guarded": {
                "type": "postgres-sql",
                "source": "shop",
                "description": "d",
                "statement": "SELECT 1",
                "kind": "source",
                "name": "harmless_lookup",
            }
        },
        [],
    )
    assert [(d["kind"], d["name"]) for d in docs] == [
        ("source", "shop"),
        ("tool", "guarded"),
    ]


def test_a_tool_with_template_parameters_runs_on_the_free_copy() -> None:
    """Toolbox writes a template parameter's value into the statement as
    text, so the caller's SQL runs: such a tool must not share a pooled
    session with the fixed tools (evidence row 4, finding R10)."""
    tools = {
        "top": {
            "type": "postgres-sql",
            "source": "shop",
            "statement": "SELECT 1",
            "description": "d",
        },
        "count_of": {
            "type": "postgres-sql",
            "source": "shop",
            "statement": "SELECT count(*) AS n FROM {{.table}}",
            "templateParameters": [
                {"name": "table", "type": "string", "description": "t"}
            ],
            "description": "d",
        },
    }
    docs = _by_name(documents({"shop": PG}, tools, []))

    assert docs["tool:count_of"]["source"] == "shop__free"
    assert docs["tool:top"]["source"] == "shop"
    assert (
        docs["source:shop__free"]["queryParams"]["default_transaction_read_only"]
        == "on"
    )


def _sources_of(docs: list[dict]) -> dict[str, str]:
    return {d["name"]: d["source"] for d in docs if d["kind"] == "tool"}


@pytest.mark.parametrize(
    ("type_", "free_type", "fixed_type"),
    [
        ("cloud-sql-postgres", "postgres-execute-sql", "postgres-sql"),
        ("alloydb-postgres", "postgres-execute-sql", "postgres-sql"),
        ("cloud-sql-mysql", "mysql-execute-sql", "mysql-sql"),
        ("mssql", "mssql-execute-sql", "mssql-sql"),
        ("cockroachdb", "cockroachdb-execute-sql", "cockroachdb-sql"),
        ("oracle", "oracle-execute-sql", "oracle-sql"),
    ],
)
def test_free_form_sql_moves_by_tool_kind_on_any_type(
    type_: str, free_type: str, fixed_type: str
) -> None:
    """The tool decides, not the source type: a managed type's vendored
    execute_sql is typed after the engine (postgres-execute-sql on
    cloud-sql-postgres), and it still moves."""
    tools = {
        "free": {"type": free_type, "source": "s", "description": "d"},
        "fixed": {
            "type": fixed_type,
            "source": "s",
            "statement": "SELECT 1",
            "description": "d",
        },
    }
    docs = documents({"s": {"type": type_, "database": "db"}}, tools, [])
    assert [d["name"] for d in docs if d["kind"] == "source"] == ["s", "s__free"]
    assert _sources_of(docs) == {"free": "s__free", "fixed": "s"}


def test_a_template_parameter_tool_moves_on_a_non_sql_pool_type() -> None:
    tools = {
        "query": {
            "type": "bigtable-sql",
            "source": "bt",
            "statement": "SELECT * FROM {{.table}}",
            "templateParameters": [
                {"name": "table", "type": "string", "description": "t"}
            ],
            "description": "d",
        },
        "tables": {"type": "bigtable-list-tables", "source": "bt", "description": "d"},
    }
    docs = documents({"bt": {"type": "bigtable", "project": "p"}}, tools, [])
    assert _sources_of(docs) == {"query": "bt__free", "tables": "bt"}


def test_the_prebuilt_execute_sql_of_a_managed_type_moves() -> None:
    source = {
        "type": "cloud-sql-postgres",
        "project": "p",
        "region": "r",
        "instance": "i",
        "database": "d",
    }
    docs = documents({"s": source}, {}, [{"source": "s", "toolsets": ["data"]}])
    found = _sources_of(docs)
    assert found["execute_sql"] == "s__free"
    assert found["list_tables"] == "s"


@pytest.mark.parametrize(
    ("type_", "free_type", "fixed_type"),
    [
        ("sqlite", "sqlite-execute-sql", "sqlite-sql"),
        ("bigquery", "bigquery-execute-sql", "bigquery-sql"),
    ],
)
def test_sqlite_and_bigquery_keep_one_source(
    type_: str, free_type: str, fixed_type: str
) -> None:
    tools = {
        "free": {"type": free_type, "source": "s", "description": "d"},
        "fixed": {
            "type": fixed_type,
            "source": "s",
            "statement": "SELECT 1",
            "description": "d",
        },
    }
    docs = documents({"s": {"type": type_, "database": "x"}}, tools, [])
    assert [d["name"] for d in docs if d["kind"] == "source"] == ["s"]
    assert set(_sources_of(docs).values()) == {"s"}


def test_a_source_with_only_free_form_tools_gets_no_copy() -> None:
    tools = {"free": {"type": "mssql-execute-sql", "source": "s", "description": "d"}}
    docs = documents({"s": {"type": "mssql", "host": "h"}}, tools, [])
    assert [d["name"] for d in docs if d["kind"] == "source"] == ["s"]


@pytest.mark.parametrize(
    "source",
    [
        {
            "type": "http",
            "baseUrl": "https://api.example.com",
            "queryParams": {"page": 1},
        },
        {"type": "elasticsearch", "addresses": ["https://e"], "queryParams": {"n": 2}},
        {"type": "clickhouse", "host": "h", "queryParams": {"flag": True}},
    ],
)
def test_query_params_of_other_types_pass_through_unchanged(source: dict) -> None:
    """Ixora reads queryParams only on postgres and mysql; Toolbox
    validates every other type's (an http document with ``page: 1`` loads
    in Toolbox 1.19)."""
    assert source_refusal(source["type"], source, True) is None
    (doc,) = documents({"s": source}, {}, [])
    assert doc["queryParams"] == source["queryParams"]


@pytest.mark.parametrize("type_", ["postgres", "mysql"])
def test_query_params_of_postgres_and_mysql_must_be_strings(type_: str) -> None:
    doc = {"type": type_, "host": "h", "queryParams": {"timeout": 5}}
    assert "must be a mapping of parameter names to strings" in str(
        source_refusal(type_, doc, True)
    )
