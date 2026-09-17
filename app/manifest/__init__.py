"""Manifest v1: schema, compiler and routes for declarative agent definitions."""

from app.manifest.compile import CompileResult, ManifestError, compile_manifest
from app.manifest.router import manifest_router
from app.manifest.schema import API_VERSION, AgentManifest, manifest_json_schema

__all__ = [
    "API_VERSION",
    "AgentManifest",
    "CompileResult",
    "ManifestError",
    "compile_manifest",
    "manifest_json_schema",
    "manifest_router",
]
