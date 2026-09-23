"""Manifest v2: schema, bundle compiler, apply/diff, versions, and the
definition guard for declarative agents."""

from app.manifest.compile import Compiled, compile_bundle
from app.manifest.router import manifest_router
from app.manifest.schema import (
    API_VERSION,
    AgentManifest,
    Bundle,
    ManifestError,
    manifest_json_schema,
)

__all__ = [
    "API_VERSION",
    "AgentManifest",
    "Bundle",
    "Compiled",
    "ManifestError",
    "compile_bundle",
    "manifest_json_schema",
    "manifest_router",
]
