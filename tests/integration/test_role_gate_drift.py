"""ixora's own-route gate and agno's managed-role provider decide alike.

The caller middleware authorizes ixora's routes with ``missing_scopes`` on the
caller's role scopes (read from agno's role store), not by asking agno's
provider. That is only sound while the two agree. For the member role and a
custom role with per-agent scopes, over one route per cell of the scope matrix
(on two agents each), the decision ``missing_scopes`` makes equals the one
agno's role engine makes for a subject holding the role, with a token that
carries no scopes. An agno bump that changes either side fails here.
"""

from __future__ import annotations

import asyncio
import re

from agno.os.authz.engine import EngineAuthorizationProvider
from agno.os.authz.native_engine import NativePolicyEngine
from agno.os.authz.provider import AuthorizationContext
from agno.os.scopes import get_resource_context_from_path
from sqlalchemy.engine import Engine

from auth.roles import role_scopes, role_slug, role_store
from auth.scopes import (
    _AGNO_SCOPE_MAPPINGS,
    ADMIN_SCOPE,
    IXORA_SCOPE_MAPPINGS,
    catalog_cells,
    missing_scopes,
)
from db.session import get_postgres_db

CUSTOM = [
    "agents:order-status:read",
    "agents:order-status:run",
    "connections:read",
    "connections:run",
    "teams:triage:run",
    "workflows:read",
]


def _routes() -> list[tuple[str, str, list[str]]]:
    """(method, path, required scopes): for each cell of the scope matrix, the
    first route that requires exactly it, else the first that requires it
    with others (``routines:write`` comes with ``schedules:write``), on agent
    (or team, workflow, …) ``order-status`` and on ``other``."""
    mappings = {**IXORA_SCOPE_MAPPINGS, **_AGNO_SCOPE_MAPPINGS}
    routes = []
    for cell in sorted(catalog_cells()):
        key = next(
            (k for k, required in mappings.items() if required == [cell]),
            None,
        ) or next(k for k, required in mappings.items() if cell in required)
        method, pattern = key.split(" ", 1)
        pattern = re.sub(r"\{[^}]+\}", "*", pattern)
        for resource_id in ("order-status", "other"):
            path = pattern.replace("*", resource_id, 1).replace("*", "x")
            routes.append((method, path, list(mappings[key])))
    return routes


def _agno_allows(subject: str, path: str, required: list[str]) -> bool:
    """agno's route gate on the role plane: its managed-role provider, as the
    gate builds the context for a token without scopes."""
    provider = EngineAuthorizationProvider(NativePolicyEngine(db=get_postgres_db()))
    resource_type, resource_id = get_resource_context_from_path(path)
    actions = {scope.rsplit(":", 1)[1] for scope in required}
    ctx = AuthorizationContext(
        principal_id=subject,
        scopes=[],
        claims={},
        resource_type=resource_type,
        resource_id=resource_id,
        action=next(iter(actions)) if len(actions) == 1 else None,
        admin_scope=ADMIN_SCOPE,
    )
    return asyncio.run(provider.aauthorize_route(ctx, required))


def test_missing_scopes_on_role_scopes_decides_as_agnos_provider(
    bound_engine: Engine,
) -> None:
    store = role_store()
    store.set_role_scopes(role_slug("ops"), list(CUSTOM), name="ops")
    store.set_role("devuser", role_slug("member"))
    store.set_role("ops-user", role_slug("ops"))

    routes = _routes()
    assert {s for _, _, required in routes for s in required} >= set(catalog_cells())
    checked = 0
    disagreements = []
    for subject, role in (("devuser", "member"), ("ops-user", "ops")):
        scopes = role_scopes(role)
        for method, path, required in routes:
            ixora = not missing_scopes(scopes, required, path)
            agno = _agno_allows(subject, path, required)
            if ixora != agno:
                disagreements.append((role, method, path, required, ixora, agno))
            checked += 1

    assert disagreements == []
    assert checked == 2 * len(routes)
    # The custom role decides per agent, both ways.
    ops = role_scopes("ops")
    assert not missing_scopes(ops, ["agents:run"], "/agents/order-status/runs")
    assert missing_scopes(ops, ["agents:run"], "/agents/other/runs")
