"""Regenerate the CLI-facing component manifest: ``python -m app.packs``.

Writes ``app/config/deployments/manifest.json`` from the declared pack catalog.
Pass ``--version N`` (or ``make manifest MANIFEST_VERSION=N``) to set the
manifest schema version. Wired to ``make manifest``; gated by ``make manifest-check``.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from app.packs import MANIFEST_VERSION, write_manifest

if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="python -m app.packs")
    parser.add_argument(
        "--version",
        type=int,
        default=MANIFEST_VERSION,
        help=f"Manifest schema version to emit (default: {MANIFEST_VERSION}).",
    )
    args = parser.parse_args()

    manifest = (
        Path(__file__).resolve().parent.parent / "config/deployments/manifest.json"
    )
    write_manifest(manifest, version=args.version)
    print(f"Wrote {manifest} (version {args.version})")
