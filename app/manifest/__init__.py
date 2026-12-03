"""Manifest v2: schema, bundle compiler, apply/diff, versions, and the
definition guard for declarative agents."""

from app.manifest.compile import compile_bundle
from app.manifest.router import manifest_router
from app.manifest.schema import Bundle, ManifestError

__all__ = ["Bundle", "ManifestError", "compile_bundle", "manifest_router"]
