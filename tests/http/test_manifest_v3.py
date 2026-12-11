"""ixora/v3 manifests: compile, diff classification, the
schema route, and apply / diff / rollback through the manifest routes, with
:mod:`sources.service` faked (its own tests: tests/unit/test_sources.py) and
Toolbox's binary never run."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
import toolbox.service as toolbox_service

import sources.service as sources_mod
from app.manifest import Bundle, compile_bundle
from app.manifest.diff import classify
from app.manifest.schema import (
    ManifestError,
    SourceResult,
    manifest_json_schema_v3,
)
from runtime.agents import definition_surface
from tests.fixtures.dns import fake_source_dns
from tests.fixtures.manifests import stub_platform
from tests.http.test_manifest_router import (  # noqa: F401 (fixtures)
    ADAM,
    _as_current,
    client,
    db,
    wiring,
)

ROOT = Path(__file__).resolve().parents[2]

PG = {
    "type": "postgres",
    "host": "db.example.com",
    "port": 5432,
    "database": "shop",
    "user": "reader",
    "password": "${SHOP_PASSWORD}",
}
IBMI = {
    "type": "ibmi",
    "host": "ibmi.example.com",
    "user": "agentsvc",
    "password": "${PROD_PASSWORD}",
}
TOP = {
    "type": "postgres-sql",
    "source": "shop",
    "description": "Top customers",
    "statement": "SELECT name FROM customers LIMIT 10",
}
HOLDS = {
    "type": "ibmi-sql",
    "source": "prod",
    "description": "Open holds",
    "statement": "SELECT * FROM ORDLIB.HOLDS",
}


def _manifest(**fields: Any) -> dict[str, Any]:
    return {
        "apiVersion": "ixora/v3",
        "kind": "Agent",
        "id": "sales",
        "name": "Sales",
        **fields,
    }


def _compile(**fields: Any) -> Any:
    return compile_bundle(Bundle.model_validate({"manifest": _manifest(**fields)}))


@pytest.fixture(autouse=True)
def _platform(monkeypatch) -> None:
    stub_platform(monkeypatch)
    fake_source_dns(monkeypatch)


# -- compile ---------------------------------------------------------------


def test_a_mixed_agent_runs_its_ibmi_tool_on_its_ibmi_source() -> None:
    compiled = _compile(
        sources={"shop": PG, "prod": IBMI},
        tools={"top_customers": TOP, "open_holds": HOLDS},
    )
    assert compiled.ibmi_sources == ["prod"]
    deps = compiled.config["dependencies"]
    assert deps["ibmi_tool_sources"] == {"open_holds": "prod"}
    # No prebuilt entry: no built-in IBM i tool needs a default source.
    assert deps["ibmi_default_source"] is None
    assert deps["toolbox"] == {
        "sources": {"shop": {**PG, "access": "read_only"}},
        "tools": {"top_customers": TOP},
        "prebuilt": [],
    }
    assert compiled.config["metadata"]["ixora"]["manifest"] == "ixora/v3"
    assert compiled.definition["apiVersion"] == "ixora/v3"
    assert compiled.definition["sources"]["prod"]["port"] == 8076
    assert compiled.definition["ibmi"]["tools"]["open_holds"]["source"] == "prod"
    # The carriers of its ibmi-sql tool are there, and no built-in tool
    # without a prebuilt entry; Toolbox's are not agno tools of the config.
    names = [t["name"] for t in compiled.config["tools"]]
    assert names == ["run_tool", "describe_tool", "list_tools"]
    assert any("read-only login" in w for w in compiled.warnings)
    # Secrets never reach the definition.
    assert "${SHOP_PASSWORD}" in json.dumps(compiled.definition)


def test_an_ibmi_source_without_prebuilt_has_no_built_in_tools() -> None:
    compiled = _compile(sources={"prod": IBMI})
    assert compiled.config["tools"] == []
    assert compiled.config["dependencies"]["ibmi_toolsets"] == []
    assert compiled.definition["ibmi"]["prebuilt"] is None


@pytest.mark.parametrize(
    ("toolsets", "tools"),
    [
        (["sql"], ["validate_and_run_sql", "validate_sql"]),
        (["discovery"], ["list_schemas", "list_tables", "list_columns", "describe"]),
        (["cl"], ["run_cl"]),
        (
            ["cl", "sql"],
            ["validate_and_run_sql", "run_cl", "validate_sql"],
        ),
    ],
)
def test_the_reserved_toolsets_attach_exactly_their_tools(
    toolsets: list[str], tools: list[str]
) -> None:
    compiled = _compile(
        sources={"prod": IBMI}, prebuilt=[{"source": "prod", "toolsets": toolsets}]
    )
    assert [t["name"] for t in compiled.config["tools"]] == tools
    # Reserved names are not YAML toolsets: they never reach the scope.
    assert compiled.config["dependencies"]["ibmi_toolsets"] == []
    assert compiled.definition["ibmi"]["prebuilt"] == {
        "source": "prod",
        "toolsets": toolsets,
    }


def test_a_yaml_toolset_attaches_the_carriers_and_a_write_one_run_write_tool() -> None:
    reads = _compile(
        sources={"prod": IBMI},
        prebuilt=[{"source": "prod", "toolsets": ["system_health"]}],
    )
    assert [t["name"] for t in reads.config["tools"]] == [
        "run_tool",
        "describe_tool",
        "list_tools",
    ]
    assert reads.config["dependencies"]["ibmi_toolsets"] == ["system_health"]
    # security_all holds tools declared confirm: true.
    writes = _compile(
        sources={"prod": IBMI},
        prebuilt=[{"source": "prod", "toolsets": ["security_all"]}],
    )
    assert "run_write_tool" in [t["name"] for t in writes.config["tools"]]


def test_run_write_tool_attaches_for_an_ibmi_sql_tool_that_writes() -> None:
    write = {**HOLDS, "statement": "UPDATE ORDLIB.HOLDS SET X = 1"}
    write["confirm"] = True
    compiled = _compile(sources={"prod": IBMI}, tools={"release": write})
    assert [t["name"] for t in compiled.config["tools"]] == [
        "run_tool",
        "run_write_tool",
        "describe_tool",
        "list_tools",
    ]


def test_adding_a_reserved_toolset_changes_the_digest() -> None:
    sql = _compile(
        sources={"prod": IBMI}, prebuilt=[{"source": "prod", "toolsets": ["sql"]}]
    )
    both = _compile(
        sources={"prod": IBMI},
        prebuilt=[{"source": "prod", "toolsets": ["sql", "cl"]}],
    )
    assert sql.digest != both.digest


def test_a_source_name_ending_in_free_is_reserved() -> None:
    with pytest.raises(ManifestError, match="cannot end in __free"):
        _compile(sources={"shop__free": PG})


def test_an_unknown_ibmi_toolset_is_refused() -> None:
    with pytest.raises(ManifestError, match="unknown toolsets nope"):
        _compile(
            sources={"prod": IBMI}, prebuilt=[{"source": "prod", "toolsets": ["nope"]}]
        )


def test_a_toolbox_only_agent_has_no_ibmi_tools_or_sources() -> None:
    compiled = _compile(sources={"shop": PG}, tools={"top_customers": TOP})
    assert compiled.ibmi_sources == []
    assert compiled.config["tools"] == []
    assert compiled.config["dependencies"]["ibmi_tool_sources"] == {}
    assert "requires" not in compiled.definition
    assert compiled.v3 is not None and not compiled.v3.ibmi
    assert compiled.v3.secrets == ["SHOP_PASSWORD"]


def test_an_ibmi_only_agent_has_no_toolbox_dependency() -> None:
    compiled = _compile(sources={"prod": IBMI}, prebuilt=["prod"])
    assert "toolbox" not in compiled.config["dependencies"]


def test_the_surface_carries_toolbox_only_when_present() -> None:
    toolbox = _compile(sources={"shop": PG}, tools={"top_customers": TOP})
    changed = copy.deepcopy(toolbox.config)
    changed["dependencies"]["toolbox"]["tools"]["top_customers"]["statement"] = "x"
    assert definition_surface(changed) != definition_surface(toolbox.config)
    # Without the key, the surface is what it was before v3 existed.
    del changed["dependencies"]["toolbox"]
    plain = copy.deepcopy(toolbox.config)
    plain["dependencies"]["toolbox"] = None
    assert definition_surface(changed) == definition_surface(plain)


def test_prebuilt_entries_attach_toolbox_collections() -> None:
    compiled = _compile(
        sources={"shop": PG},
        prebuilt=[{"source": "shop", "toolsets": ["data"], "exclude": ["list_views"]}],
    )
    assert compiled.v3 is not None
    tools = compiled.v3.sources["shop"].tools
    assert tools and "list_views" not in tools
    assert compiled.config["dependencies"]["toolbox"]["prebuilt"] == [
        {
            "source": "shop",
            "toolsets": ["data"],
            "exclude": ["list_views"],
            "confirm": [],
        }
    ]


def test_tool_files_merge_into_tools() -> None:
    body = {
        "manifest": _manifest(sources={"shop": PG}, tool_files=["tools/shop.yaml"]),
        "files": {
            "tools/shop.yaml": "tools:\n  top_customers:\n"
            + "".join(f"    {k}: {json.dumps(v)}\n" for k, v in TOP.items())
        },
    }
    compiled = compile_bundle(Bundle.model_validate(body))
    assert compiled.config["dependencies"]["toolbox"]["tools"] == {"top_customers": TOP}


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"sources": {"shop": {**PG, "password": "hunter2"}}}, "must be a reference"),
        ({"sources": {"shop": {**PG, "type": "nosuchdb"}}}, "not a source type"),
        ({"sources": {"prod": {**IBMI, "access": "read_only"}}}, "options.access"),
        (
            {"sources": {"shop": PG}, "tools": {"t": {**TOP, "source": "nope"}}},
            "must name a declared source",
        ),
        (
            {"sources": {"shop": PG}, "tools": {"t": {**HOLDS, "source": "shop"}}},
            "ibmi-sql tools run on ibmi sources",
        ),
        (
            {
                "sources": {"prod": IBMI},
                "tools": {"t": {**HOLDS, "security": {"readOnly": True}}},
            },
            "security.readOnly is gone",
        ),
        (
            {"sources": {"shop": PG}, "prebuilt": ["nope"]},
            "not a declared source",
        ),
        (
            {"sources": {"a": IBMI, "b": IBMI}, "prebuilt": ["a", "b"]},
            "both ibmi sources",
        ),
        (
            {
                "sources": {"prod": IBMI},
                "prebuilt": [{"source": "prod", "exclude": ["x"]}],
            },
            "exclude and confirm are for Toolbox sources",
        ),
        (
            {
                "sources": {"shop": PG},
                "tools": {"execute_sql": TOP},
                "prebuilt": [{"source": "shop", "toolsets": ["data"]}],
            },
            "attaches a prebuilt tool of that name",
        ),
        (
            {
                "sources": {"shop": PG, "prod": IBMI},
                "tools": {"run_cl": TOP},
                "prebuilt": [{"source": "prod", "toolsets": ["cl"]}],
            },
            "an IBM i tool and a Toolbox tool",
        ),
        # Ixora writes kind and name: a document cannot make a source a tool
        # Ixora does not list, or serve a tool under another name than the
        # one it confirms.
        (
            {"sources": {"shop": PG, "rogue": {**PG, "kind": "tool"}}},
            "kind is set by Ixora",
        ),
        (
            {"sources": {"shop": PG}, "tools": {"t": {**TOP, "name": "other"}}},
            "name is set by Ixora",
        ),
        # A declared name may not replace a variable the child reads.
        ({"sources": {"shop": {**PG, "password": "${PATH}"}}}, "PATH cannot name"),
        (
            {"sources": {"shop": {**PG, "user": "${LD_PRELOAD}"}}},
            "LD_PRELOAD cannot name",
        ),
        ({"sources": {"prod": {**IBMI, "password": "${HOME}"}}}, "HOME cannot name"),
    ],
)
def test_v3_refusals(fields: dict[str, Any], message: str) -> None:
    with pytest.raises(ManifestError) as caught:
        _compile(**fields)
    assert message in caught.value.detail


def test_literal_credentials_and_sqlite_carry_warnings() -> None:
    compiled = _compile(
        sources={
            "shop": {
                **PG,
                "queryParams": {"password": "shop-ro-pass", "sslmode": "disable"},
            },
            "docs": {"type": "mongodb", "uri": "mongodb://u:hunter2@h/db"},
            "inv": {"type": "sqlite", "database": "/data/inv.db"},
        }
    )
    assert compiled.v3 is not None
    warnings = "\n".join(compiled.v3.warnings)
    assert (
        "sources.shop.queryParams.password: a credential written as literal text "
        "is stored as written; use a ${NAME} reference so the vault holds it."
    ) in warnings
    assert "sources.docs.uri: a credential" in warnings
    assert "sslmode" not in warnings
    assert (
        "ATTACH" in warnings
        and "read-only login" not in warnings.split("sources.inv")[1]
    )


# -- diff ------------------------------------------------------------------


def _classes(old: Any, new: Any) -> list[tuple[str, str]]:
    return [(c.class_, c.summary) for c in classify(old.definition, new.definition)]


def test_sources_and_toolbox_tools_classify_as_surface_or_content() -> None:
    base = _compile(sources={"shop": PG}, tools={"top_customers": TOP})
    added = _compile(sources={"shop": PG, "prod": IBMI}, tools={"top_customers": TOP})
    assert ("surface", "+ source prod (ibmi)") in _classes(base, added)
    reworded = _compile(
        sources={"shop": PG},
        tools={"top_customers": {**TOP, "statement": "SELECT 2"}},
    )
    assert _classes(base, reworded) == [("content", "top_customers statement")]
    repointed = _compile(
        sources={"shop": {**PG, "host": "other"}}, tools={"top_customers": TOP}
    )
    assert _classes(base, repointed) == [("surface", "source shop host")]
    with_prebuilt = _compile(
        sources={"shop": PG}, tools={"top_customers": TOP}, prebuilt=["shop"]
    )
    assert _classes(base, with_prebuilt) == [("surface", "+ prebuilt shop (default)")]


# -- schema ----------------------------------------------------------------


def test_the_committed_v3_schema_is_current(client) -> None:  # noqa: F811
    committed = json.loads(
        (ROOT / "docs/schemas/agent-manifest.v3.schema.json").read_text()
    )
    assert committed == manifest_json_schema_v3()
    assert client.get("/manifests/schema").json() == committed


# -- apply, diff, rollback through the routes --------------------------------


@pytest.fixture
def sources(monkeypatch) -> SimpleNamespace:
    calls: list[tuple[str, Any]] = []
    prepared = MagicMock()

    def prepare(compiled, bundle, principal):
        calls.append(("prepare", sorted(bundle.secrets)))
        return prepared

    def store(compiled, prep, principal):
        calls.append(("store", compiled.agent_id))
        return [
            SourceResult(
                name="shop", type="postgres", engine="toolbox", status="created",
                connection=None, access="read_only", enforced_by="grants",
                tools=["top_customers"],
            )
        ]  # fmt: skip

    service = SimpleNamespace(prepare=prepare, store=store, rows=lambda _: {})
    monkeypatch.setattr(sources_mod, "get_sources_service", lambda: service)
    monkeypatch.setattr(toolbox_service, "available", lambda: True)
    return SimpleNamespace(calls=calls, prepared=prepared)


def _body(**extra: Any) -> dict[str, Any]:
    return {
        "manifest": _manifest(sources={"shop": PG}, tools={"top_customers": TOP}),
        **extra,
    }


def test_apply_prepares_writes_then_stores_the_sources(
    client,  # noqa: F811
    db,  # noqa: F811
    sources,
) -> None:
    resp = client.post("/manifests:apply", json=_body(secrets={"SHOP_PASSWORD": "pw"}))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["action"] == "created"
    assert body["sources"][0]["name"] == "shop"
    assert "bind_command" not in body and "default_connection" not in body
    assert sources.calls == [("prepare", ["SHOP_PASSWORD"]), ("store", "sales")]
    assert "pw" not in resp.text


def test_an_unchanged_apply_still_stores_the_sources(
    client,  # noqa: F811
    db,  # noqa: F811
    sources,
) -> None:
    _as_current(db, _body(), version=3)
    resp = client.post("/manifests:apply", json=_body(secrets={"SHOP_PASSWORD": "new"}))
    assert resp.json()["action"] == "unchanged"
    assert [c[0] for c in sources.calls] == ["prepare", "store"]
    db.upsert_config.assert_not_called()


def test_a_failed_write_discards_what_prepare_did(
    client,  # noqa: F811
    db,  # noqa: F811
    sources,
) -> None:
    db.create_component_with_config.side_effect = ValueError("taken")
    resp = client.post("/manifests:apply", json=_body())
    assert resp.status_code == 409
    sources.prepared.discard.assert_called_once()
    assert [c[0] for c in sources.calls] == ["prepare"]


def test_a_diff_reports_sources_without_secrets(
    client,  # noqa: F811
    db,  # noqa: F811
    sources,
) -> None:
    resp = client.post("/manifests:diff", json=_body())
    assert resp.status_code == 200, resp.text
    assert sources.calls == []
    [shop] = resp.json()["sources"]
    assert (shop["name"], shop["status"], shop["engine"]) == ("shop", "new", "toolbox")


def test_sources_refusals_pass_through(
    client,  # noqa: F811
    db,  # noqa: F811
    monkeypatch,
) -> None:
    from app.errors import ApiError

    def prepare(*_: Any) -> Any:
        raise ApiError(400, "secret_missing", "No value", names=["SHOP_PASSWORD"])

    monkeypatch.setattr(
        sources_mod,
        "get_sources_service",
        lambda: SimpleNamespace(prepare=prepare, rows=lambda _: {}),
    )
    resp = client.post("/manifests:apply", json=_body())
    assert resp.status_code == 400
    assert resp.json() == {
        "detail": "No value",
        "error_id": "secret_missing",
        "names": ["SHOP_PASSWORD"],
    }
    db.create_component_with_config.assert_not_called()


def _rollback_service(monkeypatch, rows: dict[str, Any]) -> Any:
    """A real SourcesService over fake rows and connections, recording what
    a successful rollback restores."""
    from sources.service import SourcesService

    service = SourcesService(engine=MagicMock(), vault=MagicMock())
    service.restored = []  # type: ignore[attr-defined]
    monkeypatch.setattr(service, "rows", lambda agent_id: rows)
    monkeypatch.setattr(
        service,
        "restore",
        lambda principal, agent_id, config: service.restored.append(  # type: ignore[attr-defined]
            (agent_id, definition_surface(config))
        ),
    )
    connections = SimpleNamespace(by_ids=lambda ids: {})
    monkeypatch.setattr(sources_mod, "get_connections_service", lambda: connections)
    monkeypatch.setattr(sources_mod, "get_sources_service", lambda: service)
    return service


def _shop_row() -> Any:
    from sources.service import SourceRow

    return SourceRow("sales", "shop", "postgres", {}, {}, uuid4())


def test_rollback_refuses_a_version_with_other_sources(
    client,  # noqa: F811
    db,  # noqa: F811
    monkeypatch,
) -> None:
    _rollback_service(monkeypatch, {"shop": _shop_row()})
    current = compile_bundle(Bundle.model_validate(_body()))
    older = _compile(
        sources={"shop": {**PG, "host": "old"}}, tools={"top_customers": TOP}
    )
    db.get_component.return_value = {"current_version": 2, "user_id": "adam"}
    db.get_config.side_effect = lambda agent_id, version: {
        "config": (current if version == 2 else older).config
    }
    resp = client.post("/agents/sales/versions/1/current")
    assert resp.status_code == 409
    assert resp.json()["error_id"] == "sources_changed"
    db.set_current_version.assert_not_called()


def test_rollback_to_a_v2_version_needs_conversion(
    client,  # noqa: F811
    db,  # noqa: F811
    monkeypatch,
) -> None:
    """A version an ixora/v2 manifest wrote no longer runs: rollback refuses
    it before any source check."""
    service = _rollback_service(monkeypatch, {"shop": _shop_row()})
    service.rollback_check = lambda *_: pytest.fail("no source check")  # type: ignore[attr-defined]
    current = compile_bundle(Bundle.model_validate(_body()))
    v2 = {"metadata": {"ixora": {"managed_by": "manifest", "manifest": "ixora/v2"}}}
    db.get_component.return_value = {"current_version": 2, "user_id": "adam"}
    db.get_config.side_effect = lambda agent_id, version: {
        "config": current.config if version == 2 else v2
    }
    resp = client.post("/agents/sales/versions/1/current")
    assert (resp.status_code, resp.json()["error_id"]) == (
        409,
        "agent_needs_conversion",
    )
    db.set_current_version.assert_not_called()


def test_rollback_to_the_same_sources_rebinds_them(
    client,  # noqa: F811
    db,  # noqa: F811
    monkeypatch,
) -> None:
    service = _rollback_service(monkeypatch, {"shop": _shop_row()})
    current = compile_bundle(Bundle.model_validate(_body()))
    older = _compile(
        sources={"shop": PG},
        tools={"top_customers": {**TOP, "statement": "SELECT 0"}},
    )
    db.get_component.return_value = {"current_version": 2, "user_id": "adam"}
    db.get_config.side_effect = lambda agent_id, version: {
        "config": (current if version == 2 else older).config
    }
    db.set_current_version.return_value = True
    resp = client.post("/agents/sales/versions/1/current")
    assert resp.status_code == 200, resp.text
    assert service.restored == [("sales", definition_surface(older.config))]


def test_rollback_to_a_missing_version_is_not_found(
    client,  # noqa: F811
    db,  # noqa: F811
) -> None:
    current = compile_bundle(Bundle.model_validate(_body()))
    db.get_component.return_value = {"current_version": 2, "user_id": "adam"}
    db.get_config.side_effect = lambda agent_id, version: (
        {"config": current.config} if version == 2 else None
    )
    db.set_current_version.return_value = False
    resp = client.post("/agents/sales/versions/9/current")
    assert (resp.status_code, resp.json()["error_id"]) == (404, "version_not_found")


@pytest.mark.parametrize("route", ["/manifests:apply", "/manifests:diff"])
def test_a_v2_manifest_is_refused_through_the_routes(
    client,  # noqa: F811
    db,  # noqa: F811
    route: str,
) -> None:
    resp = client.post(
        route, json={"manifest": {"kind": "Agent", "id": "sales", "name": "Sales"}}
    )
    assert resp.status_code == 400, resp.text
    assert resp.json() == {
        "detail": "ixora/v2 manifests are no longer applied; convert the agent "
        "to ixora/v3 (docs/agent-builder.md)",
        "error_id": "manifest_invalid",
    }
    db.create_component_with_config.assert_not_called()


@pytest.mark.parametrize("route", ["/manifests:apply", "/manifests:diff"])
@pytest.mark.parametrize(
    ("source", "error_id", "status"),
    [
        ({"type": "sqlite", "database": "/data/inv.db"}, "sqlite_admin_only", 403),
        ({**PG, "host": "agentos-db"}, "source_host_refused", 400),
        ({"type": "bigquery", "project": "acmedev-project"}, "source_admin_only", 403),
        (
            {"type": "redis", "address": ["203.0.113.10:6379"], "useGCPIAM": True},
            "source_admin_only",
            403,
        ),
        ({**PG, "host": "host.docker.internal"}, "source_host_refused", 400),
        (
            {"type": "oracle", "user": "u", "password": "${P}", "tnsAlias": "x"},
            "source_host_refused",
            400,
        ),
    ],
)
def test_a_member_is_refused_before_anything_runs(
    client,  # noqa: F811
    db,  # noqa: F811
    monkeypatch,
    route: str,
    source: dict[str, Any],
    error_id: str,
    status: int,
) -> None:
    """The routes check the applier before diff or apply: a member (adam)
    cannot declare a SQLite source or a cloud-identity one, point one at the
    stack itself or its host's gateway, or set Oracle's tnsAlias."""
    monkeypatch.setattr(toolbox_service, "available", lambda: True)
    monkeypatch.setattr(
        sources_mod,
        "get_sources_service",
        lambda: pytest.fail("the sources service must not run"),
    )
    resp = client.post(route, json={"manifest": _manifest(sources={"shop": source})})
    assert resp.status_code == status, resp.text
    assert resp.json()["error_id"] == error_id
    db.create_component_with_config.assert_not_called()


def test_an_http_sources_query_params_compile_as_written() -> None:
    """Ixora reads queryParams only on postgres and mysql; another type's go
    to Toolbox unchanged, a number included."""
    api = {
        "type": "http",
        "baseUrl": "https://api.example.com",
        "queryParams": {"page": 1, "verbose": True},
    }
    tool = {
        "type": "http",
        "source": "api",
        "description": "Items",
        "method": "GET",
        "path": "/items",
    }
    compiled = _compile(sources={"api": api}, tools={"items": tool})
    deps = compiled.config["dependencies"]["toolbox"]
    assert deps["sources"]["api"]["queryParams"] == {"page": 1, "verbose": True}
