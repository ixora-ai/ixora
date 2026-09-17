"""``POST /components:compile`` and ``GET /manifests/schema``.

The compile route is the only server-side piece of the declarative agent
surface: it turns a v1 manifest into the ``ComponentCreate`` body agno's
native ``/components`` routes take, and nothing else. Writes go through agno,
which owns identity, ownership, link resolution and compare-and-set — see the
tracking issue (ixora#275).

Auth: inherits the app-wide ``APIKeyAuthMiddleware`` like agno's own routes;
no route-level scope, so the unauthenticated local stack keeps working.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException
from app.manifest.compile import ManifestError, compile_manifest
from app.manifest.schema import CompileRequest, CompileResponse, manifest_json_schema

manifest_router = APIRouter(tags=["manifests"])


def _compile_sync(body: CompileRequest) -> CompileResponse:
    try:
        result = compile_manifest(body.manifest, base=body.base)
    except ManifestError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail) from exc
    return CompileResponse(
        component=result.component,
        warnings=result.warnings,
        resolved=result.resolved,
    )


@manifest_router.post("/components:compile", response_model=CompileResponse)
async def compile_component(body: CompileRequest) -> CompileResponse:
    """Compile a manifest into the body ``POST /components`` takes (read-only)."""
    return await asyncio.to_thread(_compile_sync, body)


@manifest_router.get("/manifests/schema")
async def get_manifest_schema() -> dict[str, Any]:
    """The JSON Schema for a v1 ``*.agent.yaml`` manifest (editor completion)."""
    return manifest_json_schema()
