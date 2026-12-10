"""``GET /toolbox/prebuilt`` and ``GET /toolbox/prebuilt/{type}``: the
prebuilt toolsets each Toolbox source type offers to a manifest's
``prebuilt`` entries (``ixora agents prebuilt``).

The list answers ``[{type, toolsets: [{name, tools}], default}]``; one type
adds ``tools: [{name, description}]``. An unknown type is ``type_not_found``
(404).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from app.errors import ApiError, ApiRoute
from auth.dependencies import current_principal
from toolbox.render import prebuilt_catalog

toolbox_router = APIRouter(
    prefix="/toolbox",
    tags=["toolbox"],
    route_class=ApiRoute,
    dependencies=[Depends(current_principal)],
)


@toolbox_router.get("/prebuilt")
def list_prebuilt() -> list[dict[str, Any]]:
    """Every source type with prebuilt tools, and its toolsets."""
    return prebuilt_catalog()


@toolbox_router.get("/prebuilt/{type_}")
def get_prebuilt(type_: str) -> dict[str, Any]:
    """One source type's toolsets, with each tool's description."""
    for entry in prebuilt_catalog(descriptions=True):
        if entry["type"] == type_:
            return entry
    raise ApiError(
        404,
        "type_not_found",
        f"Toolbox ships no prebuilt tools for type {type_!r}; "
        "`ixora agents prebuilt` lists the types that have them.",
    )
