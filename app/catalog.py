"""The catalog: ixora/v3 manifests of the built-in agents, shipped in the
image under ``catalog/<id>/`` (``agent.yaml`` and the files it names).

``ibmi-agent``, ``ibmi-security-agent``, ``ibmi-sysadmin-agent`` and
``ibmi-knowledge-agent`` were code agents of the ibmi-core pack. An admin
applies one with ``ixora agents apply --catalog <id>``, which reads it from
``GET /catalog/{id}`` and sends it through ``POST /manifests:apply``, so a
catalog apply follows every rule of an apply. The built-in IBM i team runs on
source ``system`` of the applied ``ibmi-agent``
(:func:`sources.service.builtin_connection`), so the catalog ids are
reserved: only an admin applies one (403 ``agent_id_reserved``).

- ``GET /catalog``: ``{"agents": [{id, name, description, sources: [{name,
  type}], applied}]}``; ``applied`` says whether a manifest agent of that id
  is stored.
- ``GET /catalog/{id}``: ``{id, files: {"agent.yaml": …, "instructions.md":
  …}}``; an unknown id is 404 ``catalog_agent_not_found``.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends

from app.errors import ApiError, ApiRoute
from app.yaml_safe import load_no_aliases
from auth.dependencies import current_principal

CATALOG_DIR = Path(__file__).resolve().parents[1] / "catalog"
MANIFEST_FILE = "agent.yaml"


@cache
def catalog_ids() -> tuple[str, ...]:
    """The id of every catalog agent: each folder of :data:`CATALOG_DIR`
    that holds an ``agent.yaml``, sorted."""
    if not CATALOG_DIR.is_dir():
        return ()
    return tuple(
        sorted(
            entry.name
            for entry in CATALOG_DIR.iterdir()
            if entry.is_dir() and (entry / MANIFEST_FILE).is_file()
        )
    )


def refuse_reserved(agent_id: str, is_admin: bool) -> None:
    """403 ``agent_id_reserved`` when a non-admin applies a catalog id."""
    if not is_admin and agent_id in catalog_ids():
        raise ApiError(
            403,
            "agent_id_reserved",
            f"{agent_id} is a catalog agent: only an admin applies it, with "
            f"ixora agents apply --catalog {agent_id}.",
        )


def _files(agent_id: str) -> dict[str, str]:
    """Every file of a catalog agent's folder, by name."""
    folder = CATALOG_DIR / agent_id
    return {
        path.name: path.read_text(encoding="utf-8")
        for path in sorted(folder.iterdir())
        if path.is_file()
    }


def _summary(agent_id: str) -> dict[str, Any]:
    from runtime.agents import stored_agent

    manifest = load_no_aliases((CATALOG_DIR / agent_id / MANIFEST_FILE).read_text())
    sources = manifest.get("sources") or {}
    stored = stored_agent(agent_id)
    return {
        "id": agent_id,
        "name": manifest.get("name"),
        "description": manifest.get("description"),
        "sources": [
            {"name": name, "type": (doc or {}).get("type")}
            for name, doc in sources.items()
        ],
        "applied": stored is not None and stored.from_manifest,
    }


catalog_router = APIRouter(
    prefix="/catalog",
    tags=["catalog"],
    route_class=ApiRoute,
    dependencies=[Depends(current_principal)],
)


@catalog_router.get("")
def list_catalog() -> dict[str, Any]:
    """Every catalog agent, and whether it is applied."""
    return {"agents": [_summary(agent_id) for agent_id in catalog_ids()]}


@catalog_router.get("/{agent_id}")
def get_catalog_agent(agent_id: str) -> dict[str, Any]:
    """One catalog agent's files, to build an apply bundle from."""
    if agent_id not in catalog_ids():
        raise ApiError(
            404,
            "catalog_agent_not_found",
            f"The catalog has no agent {agent_id!r}; `ixora agents catalog` "
            "lists the ones it has.",
        )
    return {"id": agent_id, "files": _files(agent_id)}
