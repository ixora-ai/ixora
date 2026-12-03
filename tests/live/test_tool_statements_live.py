"""Curated YAML tool statements run against a real IBM i catalog.

Covers the tools whose column lists once named columns the catalog lacks
(SQL0206). Each statement is bound with its declared defaults exactly as the
toolkit binds it, on a ``read call`` job.
"""

from __future__ import annotations

import pytest

from agents.tools.ibmi.backends.mapepire import bind_named_parameters
from mapepire import DaemonServer, MapepirePool
from mapepire.connection import MAX_RESULT_BYTES
from tests.yaml.conftest import TOOLS_DIR, load_yaml

pytestmark = pytest.mark.requires_ibmi

_TOOLS = [
    ("storage.yaml", "get_asp_info"),
    ("storage.yaml", "get_disk_status"),
    ("storage.yaml", "get_disk_status_detailed"),
    ("system-health.yaml", "list_disk_units"),
    ("system-health.yaml", "list_asp_info"),
    ("library-list-security.yaml", "find_vulnerable_libraries"),
]


@pytest.mark.parametrize(("file", "tool"), _TOOLS, ids=[t for _, t in _TOOLS])
async def test_statement_runs(live_server: DaemonServer, file: str, tool: str) -> None:
    spec = load_yaml(TOOLS_DIR / file)["tools"][tool]
    sql, binds = bind_named_parameters(
        spec["statement"], {}, spec.get("parameters") or []
    )
    pool = MapepirePool(
        live_server, max_size=1, jdbc_options={"access": "read call"}, lookup_as="test"
    )
    try:
        result = await pool.execute(sql, binds, max_result_bytes=MAX_RESULT_BYTES)
    finally:
        await pool.close()
    assert result.success
